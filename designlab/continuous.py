"""Paused ngspice sessions and independent PWL replay for a stable RC topology."""
import ctypes as c
import json
import math
import os
from pathlib import Path
import sys

from chip_models import positive
from solver import Vector
from .measurements import wave,sample


def _annotate(case):
    """ngspice counts current *into* a voltage source. Report delivered charge."""
    from .transient import metrics
    wf = case['waveform']
    rows = wf['rows']
    if wf['columns'][-1] == 'source_A':
        rows = [[t, x, y, -i] for t, x, y, i in rows]
    case['signal_metrics'] = metrics(rows, ['input_V', 'output_V', 'current_A'],
                                     {'current_A': {'voltage': 'input_V'}})
    return case


class Continuous:
    def __init__(self,settings=None):
        p=settings or {}
        self.r=positive(p.get('r_ohm',1000),.1,1e10)
        self.cap=positive(p.get('c_F',1e-6),1e-15,1)
        self.v=positive(p.get('input_V',1),-50,50)
        self.ic=positive(p.get('initial_V',0),-50,50)
        self.end=positive(p.get('end_s',3*self.r*self.cap),1e-10,100)
        self.step=positive(p.get('step_s',self.end/3000),self.end/30000,self.end/300)
        if self.end/self.r/self.cap>1e5:
            raise ValueError('时窗与时间常数相差过大')
        self.log=[]
        self.count=0
        self.time=0.
        self.events=[[0.,self.v]]
        self.history=[]
        self.settings=dict(r_ohm=self.r,c_F=self.cap,input_V=self.v,initial_V=self.ic,
                           end_s=self.end,step_s=self.step)
        path=Path(os.environ.get('NGSPICE_DLL',r'E:\KiCad\bin\ngspice.dll')).resolve()
        if not path.is_file():
            raise ValueError('请指定 NGSPICE_DLL')
        with os.add_dll_directory(str(path.parent)):
            self.lib=c.CDLL(str(path))
        self.callback=c.CFUNCTYPE(c.c_int,c.c_char_p,c.c_int,c.c_void_p)(self.message)
        lib=self.lib
        lib.ngSpice_Init.argtypes=[type(self.callback)]+[c.c_void_p]*6
        lib.ngSpice_Circ.argtypes=[c.POINTER(c.c_char_p)]
        lib.ngSpice_Command.argtypes=[c.c_char_p]
        lib.ngGet_Vec_Info.argtypes=[c.c_char_p]
        lib.ngGet_Vec_Info.restype=c.POINTER(Vector)
        if lib.ngSpice_Init(self.callback,None,None,None,None,None,None):
            raise ValueError('ngspice 初始化失败')
        self.lines=['Continuous RC','Vin src 0 '+str(self.v),f'R1 src out {self.r}',f'C1 out 0 {self.cap} IC={self.ic}',
                    f'.tran {self.step} {self.end} 0 {self.step} uic','.end']
        deck=(c.c_char_p*(len(self.lines)+1))(*(s.encode('ascii') for s in self.lines),None)
        if lib.ngSpice_Circ(deck):
            raise ValueError('RC 网表装载失败')

    def message(self,raw,ident,data):
        self.log.append(raw.decode(errors='replace')[:400])
        return 0

    def cmd(self,s):
        start=len(self.log)
        if self.lib.ngSpice_Command(s.encode('ascii')) or any(
                'stderr error' in ln.lower() or 'timestep too small' in ln.lower() or 'aborted' in ln.lower()
                for ln in self.log[start:]):
            raise ValueError('连续运行失败，请重开会话。'+' '.join(self.log[-3:]))

    def vector(self,key):
        ptr=self.lib.ngGet_Vec_Info(key.encode('ascii'))
        if not ptr or ptr.contents.length>100000:
            raise ValueError('采样缺失或超过上限')
        v=ptr.contents
        return [v.real[i] for i in range(v.length)]

    def advance(self,until,input_V=None,trigger=None):
        if self.time>=self.end*(1-1e-10) or self.count>=40:
            raise ValueError('会话已到终点或达到 40 次暂停上限，请重新开始。')
        until=positive(until,self.time+self.step/100,self.end)
        level=None
        if trigger is not None:
            level=positive(trigger,-50,50)
        previous=self.time
        if input_V is not None:
            value=positive(input_V,-50,50)
            if value!=self.v:
                self.cmd(f'alter Vin = {value:.15g}')
                self.events.append([self.time,value])
                self.v=value
        if until<self.end*(1-1e-10):
            self.cmd(f'stop when time = {until:.15g}')
        if level is not None:
            y=self.vector('out')[-1] if self.count else self.ic
            op='gt' if level>y else 'lt'
            self.cmd(f'stop when v(out) {op} {level:.15g}')
        self.cmd('resume' if self.count else 'run')
        if until<self.end*(1-1e-10) or level is not None:
            self.cmd('delete all')
        t,x,y=[self.vector(k) for k in ('time','src','out')]
        if not t or len(t)!=len(x) or len(t)!=len(y) or not all(math.isfinite(v) for v in t+x+y):
            raise ValueError('采样记录不完整')
        if t[-1]<=previous or (level is None and abs(t[-1]-until)>max(self.step*.01,1e-14)):
            raise ValueError('求解器未到指定断点，禁止沿用旧波形。')
        self.count+=1
        self.time=t[-1]
        rows=[[a,b,d,(b-d)/self.r] for a,b,d in zip(t,x,y)]
        triggered=level is not None and t[-1]<until-self.step/10
        self.history.append(dict(until_s=until,time_s=self.time,input_V=self.v,trigger_V=trigger,
                                 triggered=triggered,output_V=y[-1]))
        return _annotate(dict(name='连续积分',waveform=dict(columns=['time_s','input_V','output_V','current_A'],rows=rows),
                    metrics=dict(time_s=self.time,output_V=y[-1],samples=len(t),triggered=triggered),
                    settings=self.settings,events=[v[:] for v in self.events],history=self.history[:],
                    log=self.log[:],netlist='\n'.join(self.lines),done=self.time>=self.end*(1-1e-10)))


def replay(settings,events):
    if not isinstance(events,list) or not 1<=len(events)<=41 or events[0][0]!=0:
        raise ValueError('事件序列需要从零时刻开始')
    p=settings
    r=positive(p['r_ohm'],.1,1e10)
    cap=positive(p['c_F'],1e-15,1)
    step=positive(p['step_s'],1e-15,100)
    end=positive(p['end_s'],1e-10,100)
    initial=positive(p['initial_V'],-50,50)
    pairs=[];last=None
    for t,v in events:
        positive(t,0,end)
        positive(v,-50,50)
        if last is not None:
            if t<=pairs[-1][0]:
                raise ValueError('事件时刻需要严格递增')
            pairs.append([t,last])
            t+=min(step/1000,(end-t)/10)
        pairs.append([t,v])
        last=v
    pts=' '.join(f'{t:.15g} {v:.15g}' for t,v in pairs)
    return _annotate(wave([f'Vin src 0 PWL({pts})',f'R1 src out {r}',f'C1 out 0 {cap} IC={initial}'],
                {'src':'input_V','out':'output_V','vin#branch':'source_A'},end,step,initial=True,name='事件重放'))


def score(live,replayed):
    original=live['waveform']['rows'];other=replayed['waveform']['rows']
    if not live.get('done') or abs(original[-1][0]-other[-1][0])>1e-12:
        raise ValueError('连续运行或重放未完成，不能进行对比。')
    errors=[abs(row[2]-sample(other,row[0],2)) for row in original if other[0][0]<=row[0]<=other[-1][0]]
    return max(errors)


def continuity(settings):
    p=dict(settings)
    until=p.pop('switch_s',.001)
    after=p.pop('after_V',0)
    live=Continuous(p)
    first=live.advance(until)
    final=live.advance(live.end,after)
    theoretical=live.settings['input_V']+(live.ic-live.settings['input_V'])*math.exp(-until/live.r/live.cap)
    after_v=after+(theoretical-after)*math.exp(-(live.end-until)/live.r/live.cap)
    # Independent replay is performed only after the live ngspice state is no longer needed.
    baseline=wave([f"Vin src 0 PULSE({p.get('input_V',1)} {after} {until} {live.step/1000} {live.step/1000} {live.end} {live.end*3})",
                   f'R1 src out {live.r}',f'C1 out 0 {live.cap} IC={live.ic}'],
                  {'src':'input_V','out':'output_V','vin#branch':'source_A'},live.end,live.step,initial=True,name='一次性网表')
    _annotate(baseline)
    replayed=replay(live.settings,final['events'])
    err=score(final,replayed)
    delta=score(final,baseline)
    peak=first['metrics']['output_V']
    last=final['metrics']['output_V']
    limit=.0005*max(1,abs(live.settings['input_V']),abs(after))
    ok=max(err,delta,abs(peak-theoretical),abs(last-after_v))<limit
    return dict(title='RC 暂停、改源与原状态续跑',status='pass' if ok else 'blocked',
                diagnosis=f'{until*1e3:.5g} ms 切换前 {peak:.7g} V，结束时 {last:.7g} V，重放最大偏差 {err:.3g} V。',
                cases=[final,baseline,replayed],events=final['events'],task=live.settings,
                checks=[dict(name='续跑与重放',stable=ok,max_difference_V=err),
                        dict(name='续跑与一次性网表',stable=delta<limit,max_difference_V=delta)],
                scope=['同一进程内执行 stop、alter、resume。拓扑和储能元件固定，改变拓扑须从头计算。'])


def main():
    instance=None
    for line in sys.stdin.buffer:
        try:
            o=json.loads(line)
            if instance is None:
                instance=Continuous(o['settings'])
            data=instance.advance(o['until_s'],o.get('input_V'),o.get('trigger_V'))
            print(json.dumps(data,allow_nan=False,separators=(',',':')),flush=True)
            if data['done']:
                break
        except Exception as e:
            print(json.dumps(dict(error=str(e)[:300])),flush=True)
            break


if __name__=='__main__':
    main()
