// Execute our compiled control loop in rp2040js. One request per ADC boundary.
'use strict';
const {Simulator}=require('rp2040js');
const fs=require('node:fs');
const {createHash}=require('node:crypto');
const readline=require('node:readline');
const fw=require('./control.json');
const sha=data=>createHash('sha256').update(data).digest('hex');
const bytes=Buffer.from(fw.hex,'hex');
if(sha(bytes)!==fw.sha256||sha(fs.readFileSync(__dirname+'/control.c'))!==fw.source_sha256)throw Error('Firmware checksum mismatch');
const {clock,rp2040:chip}=new Simulator();
const core=chip.core;
const ram=0x20000000;
let started=false,pin,edges=[],instructions=0,waiting=false;
chip.logger={debug(){},info(){},warn(){},error(){throw Error('RP2040 peripheral error')}};
let request=false;
const originalRead=chip.adc.onADCRead;
chip.adc.onADCRead=ch=>{
  if(ch!==0)throw Error('Unexpected ADC channel');
  originalRead(ch);
  request=true;
};
function advance(stop){
  for(let i=0;i<150000;i++){
    if(core.PC<fw.entry||core.PC>=fw.entry+bytes.length)throw Error('PC outside firmware');
    const cycles=core.executeInstruction();
    instructions++;
    clock.tick(cycles*8);
    if(stop())return;
  }
  throw Error('No firmware progress');
}
function handle(q){
  if(!started){
    const fields=[q.pin,q.lower,q.upper,q.wait];
    if(!fields.every(Number.isInteger)||q.pin<0||q.pin>25||q.lower<0||q.upper>4095||
       q.upper<=q.lower||q.wait<1||q.wait>2000)throw Error('Invalid controller parameters');
    chip.flash.set(bytes);
    fields.forEach((v,i)=>chip.writeUint32(ram+i*4,v));
    core.SP=0x20040000;
    core.PC=fw.entry;
    pin=chip.gpio[q.pin];
    pin.addListener(level=>{
      if(level===0||level===1)edges.push([clock.nanos,level]);
    });
    started=true;
  }else{
    if(!waiting||!Number.isInteger(q.adc)||q.adc<0||q.adc>4095)throw Error('Invalid ADC data');
    const count=chip.readUint32(ram+20);
    chip.adc.channelValues[0]=q.adc;
    advance(()=>chip.readUint32(ram+20)!==count);
    if(chip.readUint32(ram+16)!==q.adc)throw Error('CPU ADC readback mismatch');
  }
  request=false;
  if(!q.finish)advance(()=>request);
  waiting=request;
  if(!pin.outputEnable||pin.functionSelect!==5)throw Error('GPIO not driven by SIO');
  const result={time_ns:clock.nanos,edges,level:pin.value,conversions:chip.readUint32(ram+20),
    instructions,pc:core.PC,sha256:fw.sha256,readback:chip.readUint32(ram+16)};
  edges=[];
  return result;
}
const io=readline.createInterface({input:process.stdin,crlfDelay:Infinity});
io.on('line',line=>{
  try{process.stdout.write(JSON.stringify(handle(JSON.parse(line)))+'\n')}
  catch(err){process.stdout.write(JSON.stringify({error:err.message})+'\n');process.exitCode=1;io.close()}
});
