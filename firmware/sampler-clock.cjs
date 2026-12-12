// Couple enabled RP2040 PIO state machines to simulated time, not the browser's wall clock.
'use strict';
module.exports=function samplerClock(chip,clock,stimulus){
 const timers=[],trace=[],sources=[],dmaLog=[];
 // rp2040js cancels pending alarms on CHAN_ABORT, but lacks its status readback.
 const dma=chip.dma,dmaRead=dma.readUint32.bind(dma),dmaWrite=dma.writeUint32.bind(dma);
 let aborting=0;
 dma.writeUint32=(offset,value)=>{
  if(offset===0x444)aborting|=value&0xfff;
  return dmaWrite(offset,value);
 };
 dma.readUint32=offset=>{
  if(offset!==0x444)return dmaRead(offset);
  for(const ch of dma.channels)if(!(ch.ctrl&0x1000000))aborting&=~(1<<ch.index);
  return aborting;
 };
 for(const ch of dma.channels){
  const start=ch.start.bind(ch);
  ch.start=()=>{
   const v=start();
   if(dmaLog.length<60)dmaLog.push({channel:ch.index,read:ch.readAddr,write:ch.writeAddr,ctrl:ch.ctrl,
                     count:ch.transCount,at_ns:clock.nanos});
   return v;
  };
 }
 let executed=0,started=null,overrun=false;
 for(const [index,pio] of chip.pio.entries()){
  const units=pio.machines.map((sm,id)=>{
   const alarm=clock.createAlarm(()=>{
    if(!sm.enabled)return;
    if(executed>250000){overrun=true;return}
    if(started===null)started=clock.nanos;
    const elapsed=clock.nanos-started;
    if(stimulus&&index===0&&id===0){
     const position=Math.floor((elapsed+.01)/stimulus.period_ns);
     const value=stimulus.words[position%stimulus.words.length];
     for(let bit=0;bit<8;bit++)chip.gpio[stimulus.base+bit].setInputValue(!!(value&1<<bit));
     if(sources.length<512)sources.push({index:position,word:value,at_ns:clock.nanos});
    }
    const ticks=sm.cycles,pc=sm.pc;
    const before=sm.rxFIFO?.itemCount;
    sm.step();pio.checkChangedPins();executed++;
    if(trace.length<64)trace.push({pio:index,sm:id,at_ns:clock.nanos,pc,opcode:pio.instructions[pc],shift:sm.inputShiftReg,
       div:sm.clockDivInt+sm.clockDivFrac/256,rxBefore:before,rxAfter:sm.rxFIFO?.itemCount});
    const period=((sm.clockDivInt||65536)+sm.clockDivFrac/256)*1e9/(chip.clkSys||125000000);
    if(sm.enabled)alarm.schedule(Math.max(1,sm.cycles-ticks)*period);
   });
   return {sm,alarm};
  });
  timers.push(units);
  const write=pio.writeUint32.bind(pio);
  pio.run=()=>{};
  pio.writeUint32=(offset,value)=>{
   const state=units.map(u=>u.sm.enabled);
   write(offset,value);
   if(offset===0)units.forEach((u,i)=>{
    if(!state[i]&&u.sm.enabled)u.alarm.schedule(0);
    if(state[i]&&!u.sm.enabled)u.alarm.cancel();
   });
  };
 }
 return ()=>({executed,started,overrun,trace,sources,dma:dmaLog,
    buffers:dmaLog.filter(row=>row.write>=0x20000000&&row.write<0x20042000).slice(0,6).map(row=>({
      address:row.write,bytes:Array.from(chip.sram.slice(row.write-0x20000000,row.write-0x20000000+128))}))});
};
