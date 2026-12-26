"""User-supplied observations remain immutable. Fit and holdout have separate data fingerprints."""
import base64
import csv
from hashlib import sha256
import io
import math
from statistics import median

from chip_models import positive
from .inventory import digest
from .measurements import edges,wave

TIME={'s':1,'ms':.001,'us':1e-6,'ns':1e-9}
VOLTAGE={'V':1,'mV':.001,'uV':1e-6,'logic':1}


def parse(raw,meta):
    if len(raw)>4<<20 or not raw:
        raise ValueError('测量文件应在 4 MiB 以内。')
    if not isinstance(meta,dict) or any(not str(meta.get(k,'')).strip() for k in ('node','reference','condition')):
        raise ValueError('请选择测点、参考端并说明采集工况。')
    if str(meta.get('node')).strip()==str(meta.get('reference')).strip():
        raise ValueError('测点与参考端不能相同。')
    tu=meta.get('time_unit');vu=meta.get('value_unit')
    if tu not in TIME or vu not in VOLTAGE:
        raise ValueError('请明确时间和电压单位。')
    factor=positive(meta.get('attenuation',1),.0001,1e4)
    if vu=='logic' and factor!=1:
        raise ValueError('逻辑码不能应用电压探头衰减。')
    try:
        text=raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        text=raw.decode('gb18030')
    delim=meta.get('delimiter') or ('\t' if '\t' in text.splitlines()[0] else ';' if ';' in text.splitlines()[0] else ',')
    if delim not in (',',';','\t'):
        raise ValueError('支持逗号、分号和制表符分隔。')
    labels=[];rows=[]
    index=meta.get('column',1);start_col=meta.get('time_column',0)
    if any(type(v)!=int or not 0<=v<=128 for v in (index,start_col)) or index==start_col:
        raise ValueError('测量列索引无效。')
    for i,cells in enumerate(csv.reader(io.StringIO(text),delimiter=delim),1):
        if not cells or all(not s.strip() for s in cells):
            continue
        if max(start_col,index)>=len(cells):
            raise ValueError(f'第 {i} 行缺少选中的数据列。')
        try:
            a,b=float(cells[start_col].strip()),float(cells[index].strip())
        except ValueError:
            if not rows and not labels:
                labels=[s.strip()[:70] for s in cells[:128]]
                continue
            raise ValueError(f'第 {i} 行不是可用采样，未静默跳过。') from None
        x=a*TIME[tu];y=b*VOLTAGE[vu]*factor
        if not (math.isfinite(x) and math.isfinite(y)) or abs(x)>1e9 or abs(y)>1e7:
            raise ValueError(f'第 {i} 行的时间或幅值无效。')
        if rows and x<=rows[-1][0]:
            raise ValueError(f'第 {i} 行时间戳重复或逆行。请保留原始时序。')
        if vu=='logic' and b not in (0,1):
            raise ValueError('逻辑事件必须使用 0 或 1。')
        rows.append([x,y])
        if len(rows)>100000:
            raise ValueError('测点超过十万行，请截取明确的分析窗口。')
    if len(rows)<3:
        raise ValueError('至少需要 3 个测点。')
    deltas=[b[0]-a[0] for a,b in zip(rows,rows[1:])]
    interval=median(deltas)
    return dict(raw_sha256=sha256(raw).hexdigest(),series_sha256=digest([[float(f'{t-rows[0][0]:.11g}'),float(f'{v:.11g}')] for t,v in rows]),
        meta=meta,labels=labels,rows=rows,samples=len(rows),median_rate_Hz=1/interval,
        nonuniform=max(abs(d-interval) for d in deltas)>interval*.001,
        missing_conditions=[key for key in ('bandwidth_Hz','probe_ohm','probe_pF','temperature_C') if meta.get(key) is None])


def upload(store,req):
    raw=base64.b64decode(req.get('file',''),validate=True)
    measurement=parse(raw,req['meta'])
    key=store.put('measurement',measurement)
    path=store.folder/'raw'
    path.mkdir(exist_ok=True)
    target=path/(measurement['raw_sha256']+'.csv')
    if not target.is_file():
        target.write_bytes(raw)
    return dict(id=key,preview=measurement['rows'][:4],**{k:v for k,v in measurement.items() if k!='rows'})


def independent_records(a, b):
    if not a or not b:
        raise ValueError('缺少独立验收记录。')
    if a['raw_sha256']==b['raw_sha256'] or a['series_sha256']==b['series_sha256']:
        raise ValueError('拟合和验收不能复用同一份数据。只改文件名、时间起点或格式也不构成独立测量。')


def separate(a,b):
    independent_records(a,b)
    if a['meta']['node']!=b['meta']['node'] or a['meta']['reference']!=b['meta']['reference']:
        raise ValueError('测点或参考端不一致，请先核对两份记录。')
    if a['meta']['value_unit']=='logic' or b['meta']['value_unit']=='logic':
        raise ValueError('数字事件不能拟合 RC 放电电压。')


def fit(data):
    raw=data['rows']
    t0,v0=raw[0]
    if v0<=0:
        raise ValueError('RC 放电拟合要求正初始电压。')
    usable=[(t-t0,math.log(v/v0)) for t,v in raw if .05*v0<=v<=v0]
    if len(usable)<5 or min(y for t,y in usable)>-.4:
        raise ValueError('拟合时窗未覆盖足够的有效放电幅度。')
    slope=sum(x*y for x,y in usable)/sum(x*x for x,y in usable)
    if not math.isfinite(slope) or slope>=0:
        raise ValueError('放电斜率无效，请检查测点方向。')
    return -1/slope,len(usable)


def compare(data,tau,threshold,align_s=0):
    rows=data['rows']
    t0,v0=rows[0]
    if v0<=0 or rows[-1][0]<=t0:
        raise ValueError('验证波形没有正初值或持续时间。')
    duration=rows[-1][0]-t0
    if abs(align_s)>.2*duration:
        raise ValueError('人工对齐量不得超过记录时长的 20%。')
    data_rows=[]
    raw_errors=[];aligned_errors=[]
    for t,v in rows:
        original=v0*math.exp(-(t-t0)/tau)
        shifted=v0*math.exp(-max(0,t-t0-align_s)/tau)
        data_rows.append([t,v,original,shifted,v-original])
        raw_errors.append(v-original)
        aligned_errors.append(v-shifted)
    def rms(values):
        return math.sqrt(sum(v*v for v in values)/len(values))
    rmse=rms(raw_errors)
    crossing=edges(rows,1,v0/math.e)
    x=next((time-t0 for time,direction in crossing if direction==-1),None)
    passed=rmse<=threshold
    return dict(name=str(data['meta']['condition'])[:90],waveform=dict(columns=['time_s','external_V','model_V','aligned_model_V','residual_V'],rows=data_rows),
                metrics=dict(rmse_V=rmse,aligned_rmse_V=rms(aligned_errors),mean_error_V=sum(raw_errors)/len(raw_errors),
                             max_error_V=max(map(abs,raw_errors)),observed_tau_s=x,model_tau_s=tau,alignment_s=align_s,
                             criteria_V=threshold,samples=len(rows),status='pass' if passed else 'fail'),
                settings={k:v for k,v in data.items() if k!='rows'},
                netlist='V(t) = V0 * exp(-(t-t0)/tau)',log=['原始值直接对照。对齐不改变判据。'])


def calibrate(a,b,params,extra=None):
    separate(a,b)
    if extra:
        separate(a,extra);separate(b,extra)
    r=positive(params.get('r_ohm',220),.01,1e12)
    threshold=positive(params.get('rmse_V',.05),1e-8,1000)
    alignment=positive(params.get('align_s',0),-100,100)
    tau,n=fit(a)
    if not 1e-10<=tau<=1e6:
        raise ValueError('时间常数超出一阶校准范围。')
    cap=tau/r
    tests=[compare(data,tau,threshold,alignment) for data in (a,b,extra) if data]
    for i,c in enumerate(tests):
        c['name']=['拟合 · ','独立留出 · ','额外工况 · '][i]+c['name']
    # A separate numerical realization checks the RC mapping, not the quality of the measurement.
    deck=[f'R1 out 0 {r}',f'C1 out 0 {cap} IC=1']
    check=wave(deck,{'out':'model_V'},5*tau,tau/200,initial=True,name='ngspice 单位放电复算')
    error=max(abs(y-math.exp(-t/tau)) for t,y in check['waveform']['rows'])
    check['metrics'].update(max_error_V=error,tau_s=tau)
    tests.append(check)
    m=tests[1]['metrics']
    status='blocked' if error>1e-4 else m['status']
    checks=[dict(id='T10',name='独立记录',status=status,detail=f"独立留出 RMSE {m['rmse_V']:.5g} V，固定判据 {threshold:g} V。",cases=[1])]
    if extra:
        checks.append(dict(id='T10-extra',name='第三工况',status=tests[2]['metrics']['status'],
                      detail='第三组未参与拟合，单独记录变化。',cases=[2]))
    if tests[0]['metrics']['rmse_V']>threshold:
        status='insufficient'
    return dict(title='外部测量与一阶模型校准',status=status,cases=tests,checks=checks,
                diagnosis=f"拟合 τ = {tau*1e3:.6g} ms。假定放电电阻为 {r:g} Ω，等效容量 {cap*1e6:.6g} μF。"
                +('留出数据与模型偏差超出指定范围。' if m['status']=='fail' else '留出数据在指定误差范围内。'),
                task=dict(tau_s=tau,fit_points=n,r_ohm=r,capacitance_F=cap,threshold_V=threshold),
                scope=['只拟合第一组的正向指数放电段，按初始电压归一，第二组与可选第三组保持独立。',
                       '从单次时间常数只能得到 R × C。电阻、探头内阻、并联负载和温度条件需要单独确认。手工对齐只作显示。'])


def events(data):
    if data['meta']['value_unit']!='logic':
        raise ValueError('请选择逻辑事件文件并以 0/1 表示电平。')
    rows=data['rows']
    changed=[(r[0],r[1]) for i,r in enumerate(rows) if i==0 or r[1]!=rows[i-1][1]]
    rises=[t for t,v in changed[1:] if v==1]
    freq=(len(rises)-1)/(rises[-1]-rises[0]) if len(rises)>=2 else None
    return dict(edges=max(0,len(changed)-1),rising=len(rises),frequency_Hz=freq,
                duration_s=rows[-1][0]-rows[0][0],source=data['raw_sha256'])
