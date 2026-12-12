"""Preflight third-party cards. No uploaded deck, command block or file reference is run."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
from zipfile import ZipFile

from .templates import compile_model, measure

TI_PARTS = {
    'TL072': ('https://www.ti.com/lit/zip/sloj067','TL072.301',
              '74e89d558163615ac7a19f0c783101a6f8af77fb6d80bd3c20c6ab66426561cd'),
}
ID = r'[A-Za-z_][A-Za-z_0-9.]{0,50}'
NUM = r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+|meg|[tgkmunpf])?'
MODELS = {'D':('D','A K'), 'NPN':('Q','C B E'),'PNP':('PNP','C B E'),
          'NMOS':('M','D G S'),'PMOS':('PMOS','D G S')}


def fetch(name, refresh=False):
    import requests
    from sheet_service import saved_dir
    url,member,digest=TI_PARTS[name]
    cache=saved_dir()/'review'/'vendor'/(digest+'.lib')
    if cache.is_file() and not refresh:
        raw=cache.read_bytes()
    else:
        with requests.get(url,timeout=(5,16),stream=True) as r:
            r.raise_for_status()
            buf=bytearray()
            for chunk in r.iter_content(16384):
                buf.extend(chunk)
                if len(buf)>2<<20:
                    raise ValueError('厂商模型包超过限制')
        with ZipFile(BytesIO(buf)) as z:
            if z.getinfo(member).file_size>512000:
                raise ValueError('厂商模型过大')
            raw=z.read(member)
    if sha256(raw).hexdigest()!=digest:
        raise ValueError('厂商模型修订已改变，须重新核对脚序和语法。')
    if not cache.exists():
        cache.parent.mkdir(exist_ok=True,parents=True)
        cache.write_bytes(raw)
    return raw


def preflight(raw):
    if len(raw)>512000:
        raise ValueError('模型超过 500 KiB')
    digest=sha256(raw).hexdigest()
    lines=raw.decode('latin1').rstrip('\n\r\x1a').splitlines()
    result=dict(sha256=digest,dependencies=[],subcircuits=[],cards=[],unsupported=[],executable=False)
    level=0
    for n,line in enumerate(lines,1):
        s=line.strip()
        if not s or s.startswith('*'):
            continue
        tokens=s.split()
        op=tokens[0].lower()
        def issue(reason):
            result['unsupported'].append(dict(line=n,reason=reason,text=s[:100]))
        if len(s)>500 or not s.isascii():
            issue('行太长或编码不支持')
        if op in ('.include','.inc','.lib'):
            result['dependencies'].append(dict(line=n,name=s[len(op):].strip()[:150]))
            issue('外部依赖须另行提供并审查')
        elif op=='.subckt':
            if level:
                issue('嵌套子电路')
            if len(tokens)<4 or any('=' in x or ':' in x for x in tokens):
                issue('端口或参数表达式需适配')
            level+=1
            result['subcircuits'].append(dict(line=n,name=tokens[1] if len(tokens)>1 else '',ports=tokens[2:]))
        elif op=='.ends':
            level-=1
            if level<0:
                issue('子电路闭合不匹配')
        elif op=='.model':
            result['cards'].append(dict(line=n,name=tokens[1] if len(tokens)>1 else '',
                                        type=tokens[2].split('(')[0].upper() if len(tokens)>2 else ''))
        elif op.startswith('.') or op[0] not in 'rclideghfvmqjxk+':
            issue('不支持的指令、方言或加密内容')
        elif op.startswith('x'):
            issue('需核对内部子电路引用 '+tokens[-1][:50])
    if level:
        result['unsupported'].append(dict(line=len(lines),reason='缺少 .ends 或层级不平衡'))
    if len(result['subcircuits'])>1:
        result['unsupported'].append(dict(line=0,reason='多个顶层模型，需要拆分并确认依赖'))
    if digest==TI_PARTS['TL072'][2]:
        result.update(executable=True,adapter='TI SLOJ067',ports=['PLUS','MINUS','VP','VN','OUT'],kind='OP',
                      scope='原厂文件标注 ±15 V，单通道。模型版本只在本机引用。')
    elif len(result['cards'])==1 and not result['subcircuits'] and not result['unsupported']:
        # Parse only the numeric parameters that have an editable template representation.
        text=' '.join(s.strip().lstrip('+') for s in lines if s.strip() and not s.lstrip().startswith('*'))
        m=re.fullmatch(r'\.model\s+('+ID+r')\s+(D|NPN|PNP|NMOS|PMOS)\s*\(\s*([^()]*)\s*\)',text,re.I)
        if m:
            items=re.findall(r'([A-Za-z]\w*)\s*=\s*('+NUM+r')(?=\s|,|$)',m[3],re.I)
            rest=re.sub(r'([A-Za-z]\w*)\s*=\s*('+NUM+r')(?=\s|,|$)','',m[3],flags=re.I)
            if not rest.strip(' ,') and items:
                from .evidence import numeric
                p={key.upper():numeric(value,'') for key,value in items}
                kind=MODELS[m[2].upper()][0]
                keys={'D':{'N':'n','RS':'rs','BV':'bv'},'Q':{'BF':'beta','IS':'isat','VAF':'vaf'},
                      'M':{'KP':'kp','RD':'rd','VTO':'vth'}}[{'PNP':'Q','PMOS':'M'}.get(kind,kind)]
                values={keys[k]:(abs(v) if k=='VTO' else v) for k,v in p.items() if k in keys}
                if kind=='D' and p.get('IS',0)>0:
                    import math
                    values['vf']=.02569258*p.get('N',1)*math.log1p(.01/p['IS'])+.01*p.get('RS',0)
                    values.update(n=p.get('N',1),rs=p.get('RS',0))
                    keys['IS']='vf'
                result.update(kind=kind,params=values,adapter='转写可识别的数值为等效模板',
                              unmapped=sorted(p.keys()-keys.keys()))
    if not result.get('adapter') and not result['unsupported']:
        result['unsupported'].append(dict(line=0,reason='已登记结构，缺少经过验证的执行适配器。可按类别重建等效模型。'))
    return result


def original(raw):
    info=preflight(raw)
    if not info['executable']:
        raise ValueError('模型没有经过核对的执行适配器，请先查看预检结果')
    return dict(name='TL072',kind='OP',ports=info['ports'],params={},derived={},
                lib=raw.decode('ascii').rstrip('\x1a\r\n').splitlines(),fixture_only=False,scope=info['scope'],
                vendor=info['adapter'],sha256=info['sha256'])


def comparison(raw):
    """Same supplies, two independent DC levels and AC sweep. No vendor model is redistributed."""
    from chip_models import LIB
    p=LIB['TL072']
    models=[('类别默认',compile_model('OP')),('手册典型值近似',compile_model('OP',dict(
        gbw=p['gbw_MHz']*1e6,slew=p['slew_V_us'],lo=p['assumed_margin_V'][0],hi=p['assumed_margin_V'][1]))),
        ('TI SLOJ067',original(raw))]
    cases=[]
    for title,model in models:
        header=['RC Lab +/-15V follower','Vdd vp 0 15','Vss vn 0 -15','Vin src 0 DC 0 AC 1',
                'X1 src out vp vn out '+model['name'],'Rload out 0 100k']
        lines=header+model['lib']+['.temp 25']
        dc=measure([*lines,'.dc Vin -2 2 .05','.end'],['out'],axis='v-sweep',end=2)
        from solver import solve_deck
        ac,log=solve_deck([*lines,'.ac dec 50 100 100meg','.end'],['frequency','out'])
        curve=[[x.real,abs(y)] for x,y in zip(ac['frequency'],ac['out'])]
        from math import isfinite,sqrt
        if any(not isfinite(a+b) for a,b in curve) or curve[-1][0]<9.99e7:
            raise ValueError('交流扫描数据不完整')
        target=curve[0][1]/sqrt(2)
        cutoff=next((x+(y-x)*(a-target)/(a-b) for (x,a),(y,b) in zip(curve,curve[1:]) if a>=target>b),None)
        errors=[abs(x-y) for x,y in dc['rows']]
        if model.get('vendor'):
            dc['netlist']='\n'.join(header+['* user-local model SHA256 '+model['sha256'],'.temp 25','.dc Vin -2 2 .05','.end'])
        cases.append(dict(name=title,metrics=dict(max_error_V=max(errors),negative_V=dc['rows'][0][1],
            positive_V=dc['rows'][-1][1],cutoff_Hz=cutoff),waveform=dict(columns=['input_V','output_V'],rows=dc.pop('rows')),
            ac=dict(columns=['frequency_Hz','gain'],rows=curve),**dc))
    return dict(cases=cases,source=TI_PARTS['TL072'][0],sha256=TI_PARTS['TL072'][2],
                scope='共用 ±15 V 和 100 kΩ 跟随器。端点与带宽是模型间对照，未验证实板或 ±5 V 共模。')
