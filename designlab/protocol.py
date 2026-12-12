"""Known frames are encoded into electrical nets and decoded only from solved receiver voltages."""
from chip_models import positive
from .measurements import wave,sample,edges
from .statistics import integer


def bits(word,msb=True):
    return [word>>i&1 for i in (range(7,-1,-1) if msb else range(8))]


def word(values):
    total=0
    for b in values:
        total=total*2+b
    return total


def pwl(changes,period,high=3.3):
    data=[]
    for pos,value in changes:
        if data and data[-1][1]==value:
            continue
        if data:
            data.append((pos,data[-1][1]))
            pos+=.0002
        data.append((pos,value))
    return 'PWL('+' '.join(f'{t*period:.13g} {v*high:.9g}' for t,v in data)+')'


def frame(params):
    protocol=params.get('protocol','I2C')
    fault=params.get('fault','none')
    if protocol not in ('UART','I2C','SPI') or fault not in ('none','negative','timing','timeout'):
        raise ValueError('请选择 UART、I²C 或 SPI 及已定义的异常类型。')
    rate=positive(params.get('rate',100000),1000,10000000)
    data=integer(params.get('data',165),0,255)
    address=integer(params.get('address',80),0,127)
    r=positive(params.get('r_ohm',3300 if protocol=='I2C' else 50),.5,1e6)
    cap=positive(params.get('c_pF',50),1,10000)*1e-12
    period=1/rate
    def solve(factor):
        deck=[]
        probes={}
        def bus(node,changes,drain=False):
            if drain:
                inv=[(t,1-v) for t,v in changes]
                deck.extend([f'V{node} e{node} 0 '+pwl(inv,period),f'S{node} {node} 0 e{node} 0 pull',
                             f'R{node} high {node} {r}'])
            else:
                deck.extend([f'V{node} d{node} 0 '+pwl(changes,period),f'R{node} d{node} {node} {r}'])
            deck.append(f'C{node} {node} 0 {cap}')
            probes[node]=node+'_V'
        if protocol=='UART':
            values=[0,*bits(data,False),0 if fault=='negative' else 1]
            tx=[(0,1)]+([(i+1,v) for i,v in enumerate(values)] if fault!='timeout' else [])
            bus('rx',tx)
            size=12
        elif protocol=='I2C':
            deck+=['Vdd high 0 3.3','.model pull SW(Ron=30 Roff=1e12 Vt=1.5 Vh=.01)']
            first=bits(address<<1)
            values=first+[int(fault=='negative')]+bits(data)+[int(fault=='negative')]
            scl=[(0,1)];sda=[(0,1),(.3,0)]
            for i,b in enumerate(values):
                scl.append((1+i,0))
                if fault!='timeout' or i<5:
                    scl.append((1.50+i,1))
                sda.append((1.1+i,b))
            scl.append((19,0));sda.append((19.1,0))
            if fault!='timeout':
                scl.append((19.5,1));sda.append((19.8,1))
            bus('scl',scl,True);bus('sda',sda,True)
            size=21
        else:
            clk=[(0,0)];mosi=[(0,0)];miso=[(0,0)]
            for i,(a,b) in enumerate(zip(bits(data),bits(data^255))):
                if fault!='timeout' or i<4:
                    clk.extend([(1.5+i,1),(1.95+i,0)])
                mosi.append((1+i,a));miso.append((1+i,b if fault!='negative' or i!=3 else 1-b))
            bus('clk',clk);bus('mosi',mosi);bus('miso',miso);bus('cs',[(0,1),(.7,0),(9.3,1)])
            size=10
        end=period*size
        c=wave(deck,probes,end,period/(110*factor),name=protocol+' 帧'+(' · 半步长' if factor==2 else ''))
        rows=c['waveform']['rows']
        bad=[];measures=[]
        def read(i,t):
            if t>rows[-1][0]:
                bad.append('超过接收窗口')
                return 0
            v=sample(rows,t,i)
            value=int(v>=1.65)
            measures.append([t,i,v,value])
            if .8<v<2:
                bad.append('采样电平未建立')
            return value
        if protocol=='UART':
            falling=[t for t,d in edges(rows,1,1.65) if d<0]
            start=falling[0] if falling else None
            if start is None:
                bad.append('超时，未捕获起始位')
                decoded={}
            else:
                rxperiod=period*(1.11 if fault=='timing' else 1)
                items=[read(1,start+(1.5+i)*rxperiod) for i in range(8)]
                stop=read(1,start+9.5*rxperiod)
                decoded=dict(byte=word(items[::-1]),stop=stop)
                if not stop:
                    bad.append('UART 停止位错误')
                if decoded['byte']!=data:
                    bad.append('UART 数据不一致')
        else:
            clocks=[t for t,d in edges(rows,1,1.65) if d>0]
            times=[t+(.08 if fault!='timing' else .72)*period for t in clocks]
            if protocol=='I2C':
                times=[t for t in times if t<19*period]
                vals=[read(2,t) for t in times]
                if len(vals)!=18:
                    bad.append('时钟超时或帧长度不足')
                    decoded=dict(clock_edges=len(vals))
                else:
                    decoded=dict(address=word(vals[:7]),read=vals[7],address_ack=not vals[8],
                                 data=word(vals[9:17]),data_ack=not vals[17])
                    if not decoded['address_ack'] or not decoded['data_ack']:
                        bad.append('未收到从机应答')
                    if decoded['address']!=address or decoded['read'] or decoded['data']!=data:
                        bad.append('地址、读写方向或数据不匹配')
                    if any(not read(1,t) for t in times):
                        bad.append('采样点不在 SCL 高电平')
            else:
                active=[t for t in times if not read(4,t)]
                decoded=dict(edges=len(active),mosi=word([read(2,t) for t in active]),miso=word([read(3,t) for t in active]))
                if len(active)!=8:
                    bad.append('片选窗口内的时钟数量不符')
                if decoded['mosi']!=data or decoded['miso']!=data^255:
                    bad.append('SPI 收发字节不符')
        c['metrics'].update(decoded=decoded,issues=list(dict.fromkeys(bad)),readbacks=measures)
        return c
    cases=[solve(1),solve(2)]
    a,b=[x['metrics'] for x in cases]
    stable=a['decoded']==b['decoded'] and a['issues']==b['issues']
    ok=not b['issues']
    return dict(title=protocol+' · 电平与帧核对',status='blocked' if not stable else 'pass' if ok else 'fail',
                diagnosis='，'.join(b['issues']) or '接收端由求解后的采样电平解码，与已知发送数据一致。',
                task=dict(protocol=protocol,rate=rate,address=address,data=data,fault=fault),cases=cases,
                checks=[dict(name='解码结果',status='pass' if ok else 'fail',detail=str(b['decoded']),cases=[0,1]),
                        dict(name='减半步长',status='pass' if stable else 'blocked',detail='比较帧和全部异常标志',cases=[1])],
                scope=['独立收发测试。UART 8N1，SPI 模式 0，I²C 七位地址写一字节。未执行特定从机寄存器或外设固件。',
                       '输入电压 3.3 V，电平在 0.8–2.0 V 之间暂不判定。误码、应答和时钟在接收端独立检查。'])
