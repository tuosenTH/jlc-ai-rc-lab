"""Bounded in-memory RP2040 image reader. Only the simulator receives image bytes."""
import base64
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess

from .statistics import integer

FLASH=0x10000000
RAM=0x20000000
RAM_END=0x20042000
ROM_SHA='90b31e108faedfa6bbcfcc33ba05dac61e645108cfbbdc385f8dafc71fde44ae'
ROM_SOURCE='https://raw.githubusercontent.com/wokwi/rp2040js/a4068f7b65aafd313a9bf41c1256252f7a0df0c6/demo/bootrom.ts'
EXLINK_SHA='7f79fe921ed39ce3209f678e57d4c13ed4367c79781f46c4db36a66874fc281e'
ROOT=Path(__file__).resolve().parents[1]


def checked(ok,reason):
    if not ok:
        raise ValueError(reason)


def rom_path():
    from sheet_service import saved_dir
    return saved_dir()/'review'/'firmware'/(ROM_SHA+'.bin')


def get_rom(online=False):
    path=rom_path()
    if not path.exists() and online:
        import requests
        r=requests.get(ROM_SOURCE,timeout=(5,15),allow_redirects=False)
        r.raise_for_status()
        text=r.content.decode('ascii')
        checked(len(text)<100000 and text.count('new Uint32Array([')==1,'ROM 格式不可确认')
        raw=b''.join(int(n,16).to_bytes(4,'little') for n in re.findall(r'0x[0-9a-fA-F]{8}',
                   text.split('new Uint32Array([')[1].split(']);')[0]))
        checked(hashlib.sha256(raw).hexdigest()==ROM_SHA,'启动 ROM 文件摘要变化，拒绝使用。')
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(raw)
    if not path.is_file():
        return None
    image=path.read_bytes()
    checked(hashlib.sha256(image).hexdigest()==ROM_SHA,'本机启动 ROM 摘要错误。')
    return image


def vector(data,offset,base):
    checked(0<=offset<=len(data)-8,'映像中没有完整向量表。')
    sp,reset=struct.unpack_from('<II',data,offset)
    checked(RAM<sp<=RAM_END and sp%4==0,'向量表栈顶不在 RP2040 SRAM。')
    checked(reset&1 and base<=(reset&~1)<base+len(data),'复位向量必须是有效 Thumb 代码地址。')
    return sp,reset&~1


def uf2(raw):
    checked(512<=len(raw)<=4<<20 and len(raw)%512==0,'UF2 块长度或数量无效')
    count=len(raw)//512
    blocks={};regions=[]
    for k in range(count):
        p=k*512
        a,b,flags,addr,n,i,total,family=struct.unpack_from('<8I',raw,p)
        checked((a,b,struct.unpack_from('<I',raw,p+508)[0])==(0x0A324655,0x9E5D5157,0x0AB16F30),'UF2 文件标记错误')
        checked(flags==0x2000 and family==0xe48bff56,'需要明确带 RP2040 family ID 的 Flash UF2')
        checked(i<total==count and i not in blocks,'UF2 块重复、缺失或块数不一致')
        checked(0<n<=476 and n%4==0 and addr%4==0 and FLASH<=addr<addr+n<=FLASH+(2<<20),'UF2 地址或载荷越界')
        blocks[i]=addr
        regions.append((addr,raw[p+32:p+32+n]))
    regions.sort()
    end=FLASH
    material=bytearray()
    for start,content in regions:
        checked(start==end,'UF2 映像包含地址空洞或重叠，请核对完整文件。')
        material.extend(content)
        end+=len(content)
    sp,pc=vector(material,256,FLASH)
    return dict(format='UF2',sp=sp,entry=pc,vector=FLASH+256,blocks=count,segments=[(FLASH,bytes(material))],
                boot='使用 Flash 偏移 0x100 的应用向量。跳过第二阶段 Flash 初始化。')


def elf(raw):
    checked(52<=len(raw)<=8<<20,'ELF 长度不合规')
    head=struct.unpack_from('<16sHHIIIIIHHHHHH',raw)
    ident,kind,arch,ver,entry,offset,_,flags,size,stride,count,_,_,_=head
    checked(ident[:7]==b'\x7fELF\x01\x01\x01' and size==52 and kind==2 and arch==40 and ver==1,
            '只接受 32 位小端 ARM 可执行 ELF。')
    checked(entry&1 and not flags&0x400,'需要 Thumb 入口且不能是硬件浮点 ABI。')
    checked(0<count<=32 and stride==32 and offset+32*count<=len(raw),'ELF 程序头不完整')
    segments=[];executable=False
    for i in range(count):
        typ,pos,virtual,physical,length,mem,mode,align=struct.unpack_from('<8I',raw,offset+i*32)
        if typ!=1 or mem==0:
            continue
        checked(length<=mem and pos+length<=len(raw),'ELF 数据段截断')
        checked(virtual==physical,'暂不模拟不同装载地址的搬运段。请提供已展开的映像。')
        valid=(FLASH<=physical<physical+mem<=FLASH+(2<<20) or RAM<=physical<physical+mem<=RAM_END)
        checked(valid and all(physical>=a+len(b) or physical+mem<=a for a,b in segments),'ELF 段越界或重叠')
        segments.append((physical,raw[pos:pos+length]+bytes(mem-length)))
        executable|=bool(mode&1 and physical<=entry-1<physical+length)
    checked(executable,'ELF 入口不在已装入的可执行段中')
    sp=RAM_END;vtor=None
    for base,data in segments:
        for a in (FLASH+256,FLASH,RAM):
            if not base<=a<=base+len(data)-8:
                continue
            stack,reset=struct.unpack_from('<II',data,a-base)
            if RAM<stack<=RAM_END and reset==entry and stack%4==0:
                sp=stack;vtor=a
    return dict(format='ELF',sp=sp,entry=entry-1,vector=vtor,segments=segments,
                boot='使用 ELF 指定入口。'+('栈顶来自向量表。' if vtor else '没有匹配的复位向量，按受控测试入口设置栈顶，不作冷启动结论。'))


def load(raw,fmt,target,base=None):
    checked(target=='RP2040','请明确选择 RP2040 目标芯片。')
    checked(isinstance(raw,bytes) and 0<len(raw)<=8<<20,'固件大小超出限制。')
    if fmt=='uf2':
        image=uf2(raw)
    elif fmt=='elf':
        image=elf(raw)
    elif fmt=='bin':
        checked(base in (FLASH,FLASH+256) and base+len(raw)<=FLASH+(2<<20),'BIN 必须明确映射到 0x10000000 或 0x10000100')
        sp,entry=vector(raw,FLASH+256-base,base)
        image=dict(format='BIN',sp=sp,entry=entry,vector=FLASH+256,segments=[(base,raw)],
                   boot='手动映射 BIN 的向量表，不执行 Flash 引导。')
    else:
        raise ValueError('支持 ELF、RP2040 UF2 和向量表位置明确的 BIN。')
    image.update(target=target,sha256=hashlib.sha256(raw).hexdigest(),size=len(raw))
    return image


def execute(raw,fmt,settings=None,*,adc_codes=None):
    options=settings or {}
    image=load(raw,fmt,options.get('target'),options.get('base'))
    steps=integer(options.get('steps',200000),1,8000000)
    speed=integer(options.get('clock_Hz',125000000),1_000_000,300_000_000)
    rom=get_rom(options.get('rom_download') is True) if options.get('bootrom') else None
    if options.get('bootrom') and not rom:
        raise ValueError('未安装经过摘要核对的 RP2040 B1 ROM。可选择联网读取公开 ROM。')
    count=integer(options.get('trace_steps',16),0,256)
    pin=integer(options.get('pin',-1),-1,29)
    stop=integer(options.get('pc_break',0),0,0xffffffff)
    payload=dict(entry=image['entry'],sp=image['sp'],vtor=image.get('vector'),steps=steps,
                 speed=speed,count=count,pin=pin,stop=stop,identify=image['sha256']==EXLINK_SHA,
                 rom=base64.b64encode(rom).decode() if rom else None,
                 segments=[[a,base64.b64encode(b).decode()] for a,b in image['segments']])
    if adc_codes is not None:
        checked(len(adc_codes)<=80 and all(type(x) is int and 0<=x<=4095 for x in adc_codes),
                'ADC 回放序列不合法')
        payload['timing']=dict(codes=adc_codes)
    if image['sha256']==EXLINK_SHA and options.get('capture'):
        words=options.get('words',[0,1,2,4,8,16,32,64,128,255,85,170,129,126,195,60])
        checked(isinstance(words,list) and 1<=len(words)<=256 and all(type(w)==int and 0<=w<=255 for w in words),
                '码型需要 1 至 256 个八位值。')
        rate=integer(options.get('rate',100000),10000,500000)
        payload['stimulus']=dict(base=2,period_ns=1e9/rate,words=words,rate=rate,limit=integer(options.get('limit',64),16,256))
    proc=subprocess.run(['node',str(ROOT/'firmware/image.cjs')],input=json.dumps(payload).encode(),
                        capture_output=True,cwd=ROOT,timeout=20)
    if not proc.stdout:
        raise ValueError('未启动 RP2040 模拟进程，请检查 Node.js 与 rp2040js。')
    info=json.loads(proc.stdout)
    if info.get('error'):
        raise ValueError(info['error'])
    image['segments']=[dict(address=a,length=len(b)) for a,b in image['segments']]
    image['rom_sha256']=ROM_SHA if rom else None
    info['image']=image
    info['uart_text']=bytes(info.get('uart',[])).decode('ascii',errors='replace')
    if 'stimulus' in payload:
        info['capture']=verify_capture(info,payload['stimulus'])
    return info


def verified_image(ref):
    from .evidence import provenance
    from .scenario_timeline import require
    require(ref, 'raw', 'target', 'sha256', 'source', 'conditions', 'format')
    checked(isinstance(ref['raw'], bytes) and ref['target']=='RP2040', '需要 RP2040 原始固件字节')
    checked(ref['format'] in ('uf2', 'elf', 'bin'), '未知固件格式')
    return provenance(ref['raw'], ref['source'], ref['conditions'], ref['sha256'])


def verify_capture(info,stimulus):
    """Identify the fixed-mode payload through the real command responses, never by its expected data."""
    commands=info.get('serialRequests',[])
    stream=info.get('usb',{}).get('rx',[])
    requested=stimulus['limit']
    if not commands or commands[-1]['command']!='F':
        return dict(status='blocked',reason='原程序尚未确认全部设置或未到固定采样命令。')
    frames=[stream[a['rxOffset']:b['rxOffset']] for a,b in zip(commands,commands[1:])]
    identifier=bytes(frames[0]).decode('ascii',errors='replace')
    payload=stream[commands[-1]['rxOffset']:]
    if not identifier.startswith('SRPICO,') or not all(f==[42] for f in frames[1:]):
        return dict(status='blocked',reason='识别响应或参数确认字节不符。')
    if len(payload)<2*requested or any(not 128<=v<=255 for v in payload[:requested*2]):
        return dict(status='blocked',reason='原始 USB 数据不完整或编码与八通道模式不符。',bytes=len(payload))
    if any(v&126 for v in payload[1:requested*2:2]):
        return dict(status='blocked',reason='存在未声明的数据通道，不能按八位解码。')
    host=[(a&127)|((b&1)<<7) for a,b in zip(payload[:2*requested:2],payload[1:2*requested:2])]
    expected=[stimulus['words'][i%len(stimulus['words'])] for i in range(requested)]
    pio=info['pio']
    source=[p['word'] for p in pio['sources'][:requested]]
    chunks=[x for x in pio['buffers'] if len(x['bytes'])>=requested]
    buffer=chunks[0]['bytes'][:requested] if chunks else []
    errors=sum((v^w).bit_count() for v,w in zip(expected,host))
    actual=[p['at_ns'] for p in pio['sources'][:requested]]
    sample_rate=(len(actual)-1)*1e9/(actual[-1]-actual[0]) if len(actual)>1 and actual[-1]>actual[0] else None
    equal=(source==buffer==host==expected and sample_rate and abs(sample_rate/stimulus['rate']-1)<.001
           and pio['executed']>=requested and not pio['overrun'] and info['dual']['launched'])
    return dict(status='pass' if equal else 'fail',identifier=identifier,acknowledgements=len(frames)-1,
                actual_rate_Hz=sample_rate,expected=expected,port=source,buffer=buffer,host=host,bit_errors=errors,
                sample_times_ns=actual,payload=payload[:2*requested],dma_address=chunks[0]['address'] if chunks else None,
                scope='只核验已收到的固定采样数据区，未确认完整停止握手、上位机应用、传输上限或实板时序。')


def verified_payload(info):
    """CDC data bytes from a completed, cross-checked PIO/DMA run."""
    record = info['capture']
    data = record.get('payload', [])
    host = record.get('host', [])
    checked(record.get('status')=='pass' and record.get('bit_errors')==0 and host and
            record.get('port')==record.get('buffer')==host and len(data)==2*len(host) and
            all(type(v) is int and 128<=v<=255 for v in data) and all(v<=129 for v in data[1::2]),
            'PIO、DMA 与 USB 数据区未通过核对')
    checked([(a&127)|((b&1)<<7) for a,b in zip(data[::2],data[1::2])]==host, 'CDC 数据区解码不一致')
    return bytes(data)


def install_image(store,req):
    raw=base64.b64decode(req.get('file',''),validate=True)
    fmt=str(req.get('name','')).split('.')[-1].lower()
    base=req.get('base')
    if fmt=='axf':
        from .gd32 import validate,AXF
        code=validate(raw)
        spec=dict(format='AXF',sha256=AXF,size=len(raw),target='GD32E230',entry=0x8001ffd,
                  boot='只检查 V2.0 定时器中断、界面和步进例程，不执行整机冷启动。',segments=[(0x8000000,code)])
    else:
        spec=load(raw,fmt,req.get('target'),base)
    if req.get('rom_download') is True:
        get_rom(True)
    # Store the file separately from the report. It is never embedded in an exported result.
    directory=store.folder/'images'
    directory.mkdir(exist_ok=True)
    path=directory/(spec['sha256']+'.'+fmt)
    if not path.is_file():
        path.write_bytes(raw)
    spec['segments']=[dict(address=a,length=len(blob)) for a,blob in spec['segments']]
    spec.update(is_exlink=spec['sha256']==EXLINK_SHA,rom_available=rom_path().is_file())
    return spec


def image_data(store,sha,fmt):
    checked(isinstance(sha,str) and re.fullmatch('[0-9a-f]{64}',sha) and fmt in ('uf2','elf','bin','axf'),
            '无效固件标识')
    f=store.folder/'images'/(sha+'.'+fmt)
    checked(f.is_file(),'请先从本机提供已核对的固件文件。')
    raw=f.read_bytes()
    checked(hashlib.sha256(raw).hexdigest()==sha,'固件文件已变更，请重新导入')
    return raw


def image_bench(store,params):
    fmt=params['format']
    raw=image_data(store,params['sha256'],fmt)
    info=execute(raw,fmt,params)
    summary=f"{info['executed']} 条指令。程序计数器 0x{info['last']['pc']:08x}。{info['reason']}"
    return dict(title='外部固件入口与寄存器检查',status='insufficient' if info['state'] in ('budget','peripheral_gap','waiting') else
                'measured' if info['state'] in ('breakpoint','gpio_break') else 'blocked',diagnosis=summary,task=info['image'],
                firmware=info,cases=[],scope=[info['scope'],info['image']['boot'],
                '单步采用从同一初态执行至第 N 条指令，保留各步寄存器。未覆盖的访问会记录在日志，不能当作有效硬件应答。'])
