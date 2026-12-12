// Digital FC0 for the RP2040 clock-tree model. Unknown sources are never replaced by a nominal frequency.
'use strict';
module.exports=function attachFC0(chip,clock,warn){
 const c=chip.clocks,read=c.readUint32.bind(c),write=c.writeUint32.bind(c);
 const regs={0x80:0,0x84:0,0x88:0x1ffffff,0x8c:1,0x90:8,0x94:0,0x98:0,0x9c:0};
 const trace=[];
 let end=Infinity;
 function getHz(id){
  switch(id){
   case 1:return chip.pllSys.frequency;
   case 2:return chip.pllUsb.frequency;
   case 5:return 12000000;
   case 8:return c.refFreq;
   case 9:return c.sysFreq;
   case 10:return c.periFreq;
   case 11:return (c.usbCtrl&0x800)&&((c.usbCtrl>>5)&7)===0?chip.pllUsb.frequency/((c.usbDiv>>8)||65536):0;
   case 12:return (c.adcCtrl&0x800)&&((c.adcCtrl>>5)&7)===0?chip.pllUsb.frequency/((c.adcDiv>>8)||65536):0;
   default:return null;
  }
 }
 c.writeUint32=(offset,value)=>{
  if(offset<0x80||offset>0x94||offset%4)return write(offset,value);
  regs[offset]=value>>>0;
  if(offset===0x94){
   const src=value&0xff;
   if(src===0){regs[0x98]=0;end=Infinity;return}
   regs[0x98]=0x100;
   end=clock.nanos+980*(2**(regs[0x90]&15))+1000*regs[0x8c]/Math.max(1,regs[0x80]/1000);
  }
 };
 c.readUint32=(offset)=>{
  if(!(offset in regs))return read(offset);
  if(clock.nanos>=end){
   const src=regs[0x94]&255,hz=getHz(src);
   end=Infinity;
   const ref=c.refFreq;
   if(!hz||!ref||!regs[0x80]){
    regs[0x98]=0x10010010;regs[0x9c]=0;
    warn('FC0 计数源或参考频率未知',src);
   }else{
    const kHz=hz*regs[0x80]/ref;
    regs[0x9c]=Math.round(32*kHz)>>>0;
    regs[0x98]=kHz<regs[0x84]?0x110010:kHz>regs[0x88]?0x1010010:0x11;
   }
   if(trace.length<64)trace.push({at_ns:clock.nanos,src,hz,ref,status:regs[0x98],count:regs[0x9c]});
  }
  return regs[offset];
 };
 return trace;
};
