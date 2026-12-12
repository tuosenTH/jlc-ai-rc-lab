// Sample GPIO_IN in simulated RP2040 firmware. This process has no host callbacks from the firmware.
'use strict';
const {Simulator}=require('rp2040js');
const {createHash}=require('node:crypto');
const fs=require('node:fs');
const image=require('./capture.json');
const hash=b=>createHash('sha256').update(b).digest('hex');
function capture(q){
 const bytes=Buffer.from(image.hex,'hex');
 if(hash(bytes)!==image.sha256||hash(fs.readFileSync(__dirname+'/capture.c'))!==image.source_sha256)throw Error('采集固件摘要不符');
 if(!Number.isInteger(q.base)||q.base<0||q.base>18||!Array.isArray(q.events)||q.events.length>512)throw Error('采集边界无效');
 const {clock,rp2040:chip}=new Simulator(),core=chip.core;
 const addr=0x20001000,buf=0x20002000;
 const warnings=[];
 chip.logger={debug(){},info(){},warn(...a){if(warnings.length<12)warnings.push(a.map(String).join(' ').slice(0,160))},error(...a){throw Error(a.map(String).join(' ').slice(0,160))}};
 chip.flash.set(bytes);core.SP=0x20040000;core.PC=image.entry;
 chip.writeUint32(addr,q.base);
 let steps=0;
 function advance(predicate){
  for(let i=0;i<1000;i++){
   if(core.PC<image.entry||core.PC>=image.entry+bytes.length)throw Error('采集程序跳出允许代码段');
   clock.tick(core.executeInstruction()*8);steps++;
   if(predicate())return;
  }
  throw Error('固件未在预算内确认采样');
 }
 advance(()=>chip.readUint32(addr+4)===1);
 const setup=clock.nanos;
 const buffer=[],reads=[],breaks=[];
 let previous=0;
 for(let index=0;index<q.events.length;index++){
  const e=q.events[index];
  if(!Number.isFinite(e.ns)||e.ns<previous||!Number.isInteger(e.word)||e.word<0||e.word>255)throw Error('通道事件顺序或码值无效');
  previous=e.ns;
  const when=setup+e.ns;
  if(when<clock.nanos)throw Error('采样请求超过当前测试程序速度，不能作为高速采集证明');
  clock.tick(when-clock.nanos);
  for(let k=0;k<8;k++){
   const pin=chip.gpio[q.base+k];
   if(pin.outputEnable||!pin.inputEnable||pin.functionSelect!==5)throw Error('固件没有将端口设为 SIO 输入');
   pin.setInputValue(!!(e.word&(1<<k)));
  }
  const observed=(chip.readUint32(0xd0000004)>>>q.base)&255;
  const pc=core.PC;
  chip.writeUint32(addr+8,index+1);
  advance(()=>chip.readUint32(addr+12)===index+1);
  const stored=chip.readUint32(buf+4*index);
  if(observed!==stored)throw Error('SIO 采样与 SRAM 缓存不符');
  buffer.push(stored);
  reads.push({index,at_ns:e.ns,commit_ns:clock.nanos-setup,gpio:observed,word:stored,pc,store_pc:core.PC});
  if(index<3||(index>0&&((buffer[index-1]^stored)&1)&&breaks.length<12)){
   breaks.push({index,at_ns:e.ns,pc:core.PC,registers:Array.from(core.registers),gpio:observed,ram:buf+4*index});
  }
 }
 return {firmware:image.sha256,setup_ns:setup,instructions:steps,reads,breaks,buffer,warnings,
         host_bytes:Buffer.from(buffer).toString('hex'),clock_Hz:125000000};
}
try{process.stdout.write(JSON.stringify(capture(JSON.parse(fs.readFileSync(0,'utf8')))))}
catch(e){process.stdout.write(JSON.stringify({error:e.message.slice(0,400)}));process.exitCode=1}
