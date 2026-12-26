// Bounded guest execution. Only bytes from the validated image are mapped, never host programs.
'use strict';
const {Simulator,USBCDC}=require('rp2040js');
const fs=require('node:fs');
function emulate(q){
 const {clock,rp2040:chip}=new Simulator();let cpu=chip.core;
 const warnings=[],pins=[],access=[],steps=[],recent=[];
 const adc=[],irqEntries=[];
 let needSample=false;
 if(q.timing){
  const start=chip.adc.onADCRead;
  const finish=chip.adc.completeADCRead.bind(chip.adc);
  chip.adc.onADCRead=ch=>{
   if(adc.length>=256)throw Error('ADC trace limit');
   const code=q.timing.codes[adc.length];
   adc.push({channel:ch,at_ns:clock.nanos,code:code??null});
   if(code===undefined){needSample=true;return}
   chip.adc.channelValues[ch]=code;
   start(ch);
  };
  chip.adc.completeADCRead=(value,error)=>{
   if(adc.length)adc.at(-1).complete_ns=clock.nanos;
   return finish(value,error);
  };
  const enter=cpu.exceptionEntry.bind(cpu);
  cpu.exceptionEntry=n=>{
   if(irqEntries.length<256)irqEntries.push({exception:n,entry_ns:clock.nanos});
   return enter(n);
  };
 }
 let state='budget',reason='到达指令预算，不能据此认定应用初始化完成。',total=0;
 const warned=new Set(),usb={connected:false,rx:[],time_ns:null},serial=new USBCDC(chip.usbCtrl);
 serial.onDeviceConnected=()=>{usb.connected=true;usb.time_ns=clock.nanos};
 serial.onSerialData=data=>{if(usb.rx.length<=2048)usb.rx.push(...data)};
 const touchedPeripherals=new Set();
 let warningCount=0,waits=0;
 chip.onBreak=()=>{throw Error('CPU breakpoint')};
 let lastPC=0;
 const warn=(...args)=>{
  const text=args.join(' ').slice(0,220);
  warningCount++;if(!warned.has(text)&&warnings.length<100){warned.add(text);warnings.push({pc:lastPC,at_ns:clock.nanos,text})}
 };
 chip.logger={debug(){},info(){},warn,error:warn};
 const counter=require('./frequency.cjs')(chip,clock,warn);
 const dual=require('./dual.cjs')(chip,clock,warn);
 const uart=[];
 chip.uart[0].onByte=b=>{if(uart.length<2048)uart.push(b)};
 const serialRequests=[];
 const pioStatus=require('./sampler-clock.cjs')(chip,clock,q.stimulus);
 const commands=q.identify?['i']:[];
 if(q.stimulus)commands.push('R'+q.stimulus.rate,'L'+q.stimulus.limit,...Array.from({length:8},(_,i)=>'D10'+i),'F');
 let lastSend=-1;
 const beforeWrite=chip.writeUint32.bind(chip);
 const transfers=[];
 chip.writeUint32=(addr,value)=>{
   if(addr>=0x20000000&&addr<0x20042000&&transfers.length<128&&serialRequests.length>=12)
     transfers.push({address:addr,value:value>>>0,at_ns:clock.nanos});
   return beforeWrite(addr,value);
 };
 if(q.rom){
  const raw=Buffer.from(q.rom,'base64');
  chip.loadBootrom(new Uint32Array(raw.buffer,raw.byteOffset,raw.length/4));
 }
 for(const [a,b] of q.segments){
  const bytes=Buffer.from(b,'base64');
  if(a>=0x20000000)chip.sram.set(bytes,a-0x20000000);
  else chip.flash.set(bytes,a-0x10000000);
 }
 cpu.SP=q.sp;cpu.PC=q.entry;
 if(q.vtor)chip.writeUint32(0xe000ed08,q.vtor);
 const touched=new Set();
 const watches=[[0x4004c000,'ADC'],[0x40054000,'TIMER'],[0x40050000,'PWM'],[0x50000000,'DMA'],[0x50200000,'PIO0'],[0x50300000,'PIO1'],[0x50100000,'USB_DPRAM'],[0x50110000,'USB'],[0x40034000,'UART0'],[0x40038000,'UART1'],[0x4003c000,'SPI0'],[0x40040000,'SPI1'],[0x40044000,'I2C0'],[0x40048000,'I2C1'],[0x40014000,'IO_BANK0'],[0xd0000000,'SIO']];
 for(const op of ['readUint32','writeUint32']){
  const original=chip[op].bind(chip);
  chip[op]=function(addr,...rest){
   const a=addr>>>0;
   const v=original(a,...rest);
   if(a>=0x40000000&&a<0xe0000000){
    const key=op[0]+a;
    if(!touched.has(key)&&access.length<2048){
     touched.add(key);
     const peripheral=watches.find(([base])=>a>=base&&a<base+0x4000);
     if(peripheral)touchedPeripherals.add(peripheral[1]);
     access.push({at_ns:clock.nanos,pc:lastPC,op:op[0],address:a,peripheral:peripheral?.[1]||'system',value:(rest[0]??v)>>>0});
    }
   }
   return v;
  };
 }
 let stopped=false;
 chip.gpio.forEach((p,i)=>p.addListener(v=>{
  if(pins.length<256)pins.push({at_ns:clock.nanos,pc:lastPC,pin:i,value:v});
  if(q.pin===i&&(v===1||v===0))stopped=true;
 }));
 const snap=()=>({core:dual.active,pc:cpu.PC,at_ns:clock.nanos,registers:Array.from(cpu.registers)});
 try{
  for(total=0;total<q.steps;){
   cpu=dual.select();
   const pc=cpu.PC>>>0;
   if(pc===q.stop&&q.stop){state='breakpoint';reason='到达指定程序地址。';break}
   if(pc<16384&&!q.rom){state='missing_rom';reason='访问片内 ROM，当前未装载启动 ROM。';break}
   if(!(pc<16384||(pc>=0x10000000&&pc<0x10200000)||(pc>=0x20000000&&pc<0x20042000))){
    state='address';reason='执行地址不在可用映像和内存范围。';break;
   }
   if(cpu.waiting){
    const delta=clock.nanosToNextAlarm;
    if(!Number.isFinite(delta)||++waits>10000||delta>2e9){state='waiting';reason='处理器在等待尚未到达的外设事件。';break}
    clock.tick(delta);continue;
   }
   if(total<q.count)steps.push(snap());
   if(usb.connected&&commands.length&&clock.nanos-usb.time_ns>1000000&&
      (serialRequests.length===0||usb.rx.length>lastSend&&clock.nanos-serialRequests.at(-1).at_ns>50000)){
    const command=commands.shift();lastSend=usb.rx.length;
    serialRequests.push({at_ns:clock.nanos,command,rxOffset:lastSend});
    for(const b of Buffer.from(command+'\n','ascii'))serial.sendSerialByte(b);
   }
   lastPC=pc;
   const n=cpu.executeInstruction();
   if(!Number.isFinite(n)||n<0)throw Error('Invalid cycle count');
   dual.advance(n,q.speed,chip.readUint16(pc)===0xbf40);total++;
   if(needSample){state='adc_wait';reason='等待外部电路采样值。';break}
   if(total%256===0){recent.push(pc);if(recent.length>32)recent.shift()}
   if(stopped){state='gpio_break';reason='指定 GPIO 发生输出边沿。';break}
   if(q.stimulus&&serialRequests.length===12&&usb.rx.length>=serialRequests.at(-1).rxOffset+2*q.stimulus.limit){
    state='usb_data';reason='虚拟主机已接收指定采样数量的数据区。';break;
   }
  }
 }catch(e){state='unsupported';reason=String(e.message).slice(0,220)}
 if(warningCount&&state==='budget'){state='peripheral_gap';reason='运行到预算上限。存在未覆盖的外设访问，不能判定应用完整功能。'}
 return {state,reason,counter,dual:dual.info(),serialRequests,uart,pio:pioStatus(),transfers,executed:total,steps,recent,pins,adc,irqEntries,access,warnings,warningCount,waits,usb,last:snap(),clock_Hz:q.speed,
  peripherals:[...touchedPeripherals],scope:'RP2040 应用入口执行。双核启动握手等效，内核指令时间按指定频率近似，未认证实时性和全外设。'};
}
try{process.stdout.write(JSON.stringify(emulate(JSON.parse(fs.readFileSync(0,'utf8')))))}
catch(e){process.stdout.write(JSON.stringify({error:String(e.message).slice(0,300)}));process.exitCode=1}
