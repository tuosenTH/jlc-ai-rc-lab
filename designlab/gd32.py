"""Isolated verification of the author's GD32E230 time capture and display routines.

The fixed symbol manifest below belongs to a single published AXF. No arbitrary
uploaded program is dispatched by inferred addresses. The harness substitutes
timer latches and LCD calls; it never executes native host instructions.
"""
from hashlib import sha256
import struct

from .measurements import sample,edges
from .scope_chain import transient
from .statistics import integer

SOURCE='https://gitee.com/chen11232/GD32E230-Oscilloscope/tree/401d0f1073e0d6db86db17363c8e2bf8849db462/Oscilloscope-V2.0'
AXF='c73164df2fc5b3c654859fe005f006e3a6a6bfeb79fd6d558fa46849fa072a3c'
FLASH_SHA='bc75ffb2b36491ab69dc0fabe6707fdfdf5a5e64c44965e1be1ebdc0069d363c'
TIMER=0x40000400
FLASH=0x08000000
RAM=0x20000000
EXIT=FLASH+0xF000
SYM={'irq':0x08001FFD,'show_string':0x080018D1,'ui':0x08001949,'freq':0x20000FD8,
     'captures':0x20000FB0,'get_freq':0x08002B45,'get_pause':0x08002B5D,'set_pause':0x08003E3D,
     'key':0x08002EF1,'set_step':0x08003EDD,'get_step':0x08002BAD,'adc':0x20000010,
     'complete':0x08003E01,'wave':0x08003979,'draw':0x08000C47,'rearm':0x08000AC9,
     'max':0x20001038,'min':0x2000103C,'points':0x20001040,'period':0x2000000A,'duty':0x20000008}


def validate(raw):
    if sha256(raw).hexdigest()!=AXF:
        raise ValueError('需要已核对的 GD32E230 示波器 V2.0 AXF。其他版本的中断和显示入口不同，停止复用。')
    code=raw[0x38:0x38+29704]
    if sha256(code).hexdigest()!=FLASH_SHA:
        raise ValueError('固件装载段校验失败')
    return code


class ScopeCPU:
    def __init__(self,raw):
        try:
            import unicorn as uc
            import unicorn.arm_const as arm
        except ImportError:
            raise ValueError('GD32 指令执行需要可选依赖 unicorn==2.1.4。') from None
        self.arm=arm
        self.uc=uc
        self.machine=m=uc.Uc(uc.UC_ARCH_ARM,uc.UC_MODE_THUMB|uc.UC_MODE_MCLASS)
        m.mem_map(FLASH,0x10000)
        m.mem_write(FLASH,validate(raw))
        m.mem_protect(FLASH,0x10000,uc.UC_PROT_READ|uc.UC_PROT_EXEC)
        m.mem_map(RAM,0x2000)
        m.mem_map(0x40000000,0x1000)
        m.reg_write(arm.UC_ARM_REG_SP,RAM+0x1ff0)
        self.strings=[];self.lines=[];self.captures=[];self.access=[];self.clipped=False
        self.adc_reads=[];self.phase=''
        self.rearms=0
        for method in ('show_string','draw','rearm'):
            a=SYM[method]-1
            m.hook_add(uc.UC_HOOK_CODE,self.lcd,begin=a,end=a)
        m.hook_add(uc.UC_HOOK_MEM_READ|uc.UC_HOOK_MEM_WRITE,self.bus,begin=TIMER,end=TIMER+0xff)
        m.hook_add(uc.UC_HOOK_MEM_READ,self.read_adc,begin=RAM+0x10,end=RAM+0x7df)
        self.write(SYM['period'],1000,2)
        self.write(SYM['duty'],500,2)
        self.call('set_pause',2)
        self.call('set_step',1)

    def read_adc(self,m,typ,addr,size,value,_):
        if self.phase=='wave' and len(self.adc_reads)<1500:
            self.adc_reads.append((addr-SYM['adc'])//2)

    def bus(self,m,typ,addr,size,value,_):
        if len(self.access)<80:
            reading=typ==self.uc.UC_MEM_READ
            self.access.append(dict(pc=m.reg_read(self.arm.UC_ARM_REG_PC),address=addr,
                                op='read' if reading else 'write',value=self.read(addr,size) if reading else value))

    def lcd(self,m,address,size,_):
        a=self.arm
        args=[m.reg_read(reg) for reg in (a.UC_ARM_REG_R0,a.UC_ARM_REG_R1,a.UC_ARM_REG_R2,a.UC_ARM_REG_R3)]
        if address==SYM['show_string']-1:
            text=bytes(m.mem_read(args[2],26)).split(b'\0')[0].decode('ascii',errors='replace')
            self.strings.append(dict(x=args[0],y=args[1],text=text))
            if args[0]==55 and args[1]==106:
                self.clipped=True
                m.emu_stop()
                return
        elif address==SYM['draw']-1:
            self.lines.append(args)
        else:
            self.rearms+=1
        m.reg_write(a.UC_ARM_REG_PC,m.reg_read(a.UC_ARM_REG_LR))

    def read(self,addr,size=4):
        return int.from_bytes(self.machine.mem_read(addr,size),'little')

    def write(self,addr,value,size=4):
        self.machine.mem_write(addr,int(value).to_bytes(size,'little'))

    def call(self,key,*params):
        m=self.machine;a=self.arm
        self.phase=key
        for reg,value in zip((a.UC_ARM_REG_R0,a.UC_ARM_REG_R1,a.UC_ARM_REG_R2),params):
            m.reg_write(reg,value)
        saved=[(reg,m.reg_read(reg)) for reg in (a.UC_ARM_REG_SP,a.UC_ARM_REG_R4,a.UC_ARM_REG_R5,a.UC_ARM_REG_R6,
                                                  a.UC_ARM_REG_R7,a.UC_ARM_REG_R8,a.UC_ARM_REG_R9,a.UC_ARM_REG_R10,a.UC_ARM_REG_R11)]
        m.reg_write(a.UC_ARM_REG_LR,EXIT|1)
        self.clipped=False
        m.emu_start(SYM[key],EXIT,timeout=2_000_000,count=2_000_000)
        if m.reg_read(a.UC_ARM_REG_PC)!=EXIT and not (key=='ui' and self.clipped):
            raise ValueError('原始代码未抵达约定的返回点，停止判定。')
        for reg,v in saved:
            m.reg_write(reg,v)
        return m.reg_read(a.UC_ARM_REG_R0)

    def edge(self,tick):
        # TIMER2_INTEN.CH0, TIMER2_INTF.CH0IF, TIMER2_CH0CV from the author's peripheral headers.
        for off,value in ((0x0c,2),(0x10,2),(0x34,tick&65535)):
            self.write(TIMER+off,value)
        self.call('irq')
        if self.read(TIMER+0x10)&2:
            raise ValueError('原 IRQ 未清除捕获标志位。')
        record=dict(timer=tick&65535,freq=self.call('get_freq'),half_pair=self.read(SYM['captures'],2))
        self.captures.append(record)
        return record

    def display(self):
        self.strings=[]
        self.call('ui')
        if not self.clipped:
            raise ValueError('未观察到显示频率的调用。')
        return self.strings[-1]['text']

    def pause(self):
        return [self.call('get_pause'),self.press(),self.press()]

    def press(self):
        self.call('key',1<<9,0x10)
        return self.call('get_pause')

    def screen(self,rows,hz,step):
        step=integer(step,1,10)
        # An explicitly synthetic ADC reference and time grid. No hidden analog source at the comparator.
        vref=round(1.21/3.3*4095)
        start=2/hz
        ts=1/(hz*100)
        values=[max(0,min(4095,round(sample(rows,start+i*ts,5)/3.3*4095))) for i in range(1000)]
        self.machine.mem_write(SYM['adc'],struct.pack('<1000H',*values))
        self.call('set_step',step)
        self.call('complete',1)
        self.lines=[];self.adc_reads=[]
        self.call('wave',vref)
        points=struct.unpack('<100H',self.machine.mem_read(SYM['points'],200))
        return dict(step=self.call('get_step'),reads=self.adc_reads[:15],adc_read_count=len(self.adc_reads),
                    adc_period_s=ts,vref_code=vref,point_count=len(points),lines=len(self.lines),points=list(points),
                    min_V=struct.unpack('<f',self.machine.mem_read(SYM['min'],4))[0],
                    max_V=struct.unpack('<f',self.machine.mem_read(SYM['max'],4))[0])


def exercise(chain,raw,*,approved=None):
    if not any(d['basis'] in ('pcb','schematic') and d['role'].upper() in ('A06','PA6','PA06') for d in chain['destinations']):
        raise ValueError('没有从比较器输出到当前核心板 PA6 的互连证据。')
    cases=[];checks=[];details=[]
    for hz,amplitude,kind in [(1000,3.3,'square'),(2000,3.3,'square'),(4000,3.3,'square'),(1000,.1,'sin')]:
        cpu=ScopeCPU(raw)
        case=transient(chain,dict(hz=hz,amplitude_V=amplitude,wave=kind),factor=2,approved=approved)
        metrics=case['metrics']
        rise=[t for t,d in metrics['edges'] if d>0]
        captures=[cpu.edge(round(t*1e6)) for t in rise]
        complete=[e['freq'] for e in captures if e['half_pair']==0]
        text=cpu.display()
        screen=[cpu.screen(case['waveform']['rows'],hz,step) for step in (1,2,4)] if rise else []
        pause=cpu.pause()
        correct=(len(complete)==10 and all(f==hz for f in complete) and text.strip()==f'{hz/1000:.1f}KHz'
                 and all(s['reads'][:4]==[0,s['step'],2*s['step'],3*s['step']] for s in screen)
                 and pause==[2,1,2]) if kind=='square' else (not complete and not rise)
        metrics.update(capture_pairs=len(complete),timer_frequency_Hz=complete[-1] if complete else None,
                       display_text=text,pause_states=pause)
        details.append(dict(timer=captures,access=cpu.access,display=cpu.strings,scales=screen,pause=pause))
        checks.append(dict(id='S06-'+str(hz) if kind=='square' else 'S06-negative',
            name='原中断与显示格式',status='pass' if correct else 'fail',
            detail=f"{hz} Hz，{amplitude:g} V，完整捕获 {len(complete)} 对。显示接口收到 {text!r}。"
            +('无边沿时初始化显示 0，不代表有效的零频率测量。' if not rise else ''),cases=[len(cases)]))
        cases.append(case)
    cpu=ScopeCPU(raw)
    cpu.edge(65000)
    wrap=cpu.edge(464)
    txt=cpu.display()
    stale=cpu.call('get_freq')
    checks.append(dict(id='S06-wrap',name='16 位计数器回卷',status='pass' if wrap['freq']==1000 else 'fail',
                  detail=f"65000 → 464 实际间隔 1000 计数。原始例程读回 {wrap['freq']} Hz，屏幕格式化为 {txt}。",cases=[]))
    return dict(title='GD32E230 · 原程序捕获与显示接口',status='review' if any(c['status']=='fail' for c in checks) else 'pass',
        task=chain,reference=SOURCE,firmware=dict(sha256=AXF,code_sha256=FLASH_SHA,symbols=SYM,readback=details,
        wrap=dict(first=65000,second=464,expected_ticks=1000,actual_Hz=wrap['freq'],display=txt,last_without_irq=stale,
                  proposed_ticks=(464-65000)&65535,proposed_Hz=1000000//((464-65000)&65535))),
        checks=checks,cases=cases,diagnosis='按真实原图边沿驱动原始 TIMER2 中断例程，再读取显示函数的字符串。回卷用例单独判定。',
        scope=['仅执行指定 AXF 中的 Thumb 例程，未运行整个开机过程。计数器按 1 MHz、16 位假设把捕获值送入中断。',
               'DMA 采样缓存按模拟波形量化。LCD 驱动和重新装填 DMA 的调用在接口处记录。未模拟屏幕电气时序、真实 ADC 时钟或完整操作系统。',
               '计数器应按 (第二次 − 第一次) mod 65536 计算。单次回卷以外还需软件记录溢出次数。'])
