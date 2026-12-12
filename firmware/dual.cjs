// Shared SRAM, inter-core FIFO and Pico SDK boot handshake for two Cortex-M0+ contexts.
// Functional interleaving only. The two cores are not a cycle-accurate bus or cache model.
'use strict';
module.exports=function dual(chip,clock,warn){
 const first=chip.core,cores=[first,new first.constructor(chip)],sio=chip.sio;
 const ppbs=[chip.ppb,new chip.ppb.constructor(chip,'PPB1')];
 const read=sio.readUint32.bind(sio),write=sio.writeUint32.bind(sio);
 const queue=[[],[]],errors=[0,0],init=[],log=[],counts=[0,0],timings=[0,0];
 const bank1=new sio.constructor(chip);
 let launched=false,active=0;
 function wake(i){
  cores[i].eventRegistered=true;
  cores[i].waiting=false;
 }
 function signal(){
  for(let i=0;i<2;i++)cores[i].setInterrupt(15+i,!!(queue[i].length||errors[i]));
 }
 function trace(op,value){
  if(log.length<128)log.push({op,core:active,value:value>>>0,at_ns:clock.nanos});
 }
 sio.readUint32=offset=>{
  if(offset===0)return active;
  if(offset===0x50)return errors[active]|(queue[active].length?1:0)|(queue[1-active].length<8?2:0);
  if(offset===0x58){
   if(!queue[active].length){errors[active]|=8;signal();return 0}
   const value=queue[active].shift();
   trace('read',value);signal();return value;
  }
  if(active&&offset>=0x60&&offset<0x100)return bank1.readUint32(offset);
  return read(offset);
 };
 sio.writeUint32=(offset,value)=>{
  value=value>>>0;
  if(offset===0x50){errors[active]&=~(value&12);signal();return}
  if(offset===0x54){
   trace('write',value);
   if(!launched&&!active){
    // Core 1 ROM accepts 0,0,1,VTOR,SP,PC. It echoes each accepted word.
    if((init.length===0||init.length===1)&&value!==0){warn('不支持的双核启动序列',value);return}
    if(init.length===2&&value!==1){init.length=0;if(value!==0)return}
    init.push(value);queue[0].push(value);wake(0);
    if(init.length===6){
     const [vtor,sp,pc]=init.slice(-3);
     if(sp<=0x20000000||sp>0x20042000||!(pc&1)){
      warn('双核栈顶或复位入口无效');return;
     }
     cores[1].SP=sp;cores[1].PC=pc&~1;cores[1].VTOR=vtor;
     timings[1]=clock.nanos;launched=true;
    }
   }else if(queue[1-active].length>=8)errors[active]|=4;
   else{queue[1-active].push(value);wake(1-active)}
   signal();return;
  }
  if(active&&offset>=0x60&&offset<0x100)return bank1.writeUint32(offset,value);
  return write(offset,value);
 };
 chip.setInterrupt=(irq,level)=>{
  if(irq===15||irq===16)cores[irq-15].setInterrupt(irq,level);
  else for(const core of cores)core.setInterrupt(irq,level);
 };
 function select(){
  if(!launched)active=0;
  else if(cores[0].waiting&&!cores[1].waiting)active=1;
  else if(cores[1].waiting&&!cores[0].waiting)active=0;
  else active=timings[1]<timings[0]?1:0;
  chip.core=cores[active];chip.ppb=ppbs[active];
  return chip.core;
 }
 function advance(cycles,hz,sev){
  counts[active]++;
  timings[active]=Math.max(timings[active],clock.nanos)+cycles*1e9/hz;
  if(sev&&launched)wake(1-active);
  if(launched&&(!cores[1-active].waiting))clock.tick(Math.max(0,Math.min(...timings)-clock.nanos));
  else clock.tick(Math.max(0,timings[active]-clock.nanos));
 }
 return {select,advance,get active(){return active},info:()=>({launched,handshake:init,counts,
  pcs:cores.map(c=>c.PC),fifo:log,errors,timing:'按各核下一条指令交替推进，启动握手等效。'})};
};
