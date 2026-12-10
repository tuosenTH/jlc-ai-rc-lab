"""Read explicit single-device PDF table rows for bounded static semiconductor fits."""
import hashlib,math,re
import fitz
from sheet_models import evaluate

def refine(p,s,raw):
    if len(raw)>16_000_000 or not raw.startswith(b'%PDF'):raise ValueError('请输入 16 MB 以内 PDF')
    with fitz.open(stream=raw,filetype='pdf') as doc:
        pages=[pg.get_text(sort=True)[:50000] for pg in doc[:min(len(doc),15)]]
    digest=hashlib.sha256(raw).hexdigest()
    linked={'C111205':'00aae2bac12854c9d83042c5253d0d364d4cb1b0d190a9fbade7acf0e64b9bb3',
            'C2836082':'35873bdf690e133d80e111d10c8c7306b15007187bd67a375a5beb44a741b5df'}
    if digest!=linked.get(p['code']) and not re.search(r'(?<![A-Z0-9])'+re.escape(p['mpn'])+r'(?![A-Z0-9])',' '.join(pages),re.I):
        raise ValueError('PDF 正文与商品型号未对应，暂停拟合；请提供该型号的可检索手册')
    points=[]; notes=[]
    for page,text in enumerate(pages,1):
        if s['kind']=='D':
            if not re.search(r'Forward voltage drop',text,re.I):continue
            for ln in text.splitlines():
                m=re.search(r'\bIF\s*=\s*(\d+(?:\.\d+)?)\s*mA\s+(\d+(?:\.\d+)?)\s*(?:V\s*)?$',ln,re.I)
                if m and not re.search(r'\bIR\b',ln,re.I):
                    points.append((float(m[1])*1e-3,float(m[2]),page,ln.strip()))
        elif s['kind']=='Q':
            for ln in text.splitlines():
                m=re.search(r'hFE\(\d+\)\s+V\s*CE\s*=\s*([+-]?\d+(?:\.\d+)?)\s*V\s*,\s*IC\s*=\s*([+-]?\d+(?:\.\d+)?)\s*mA\s+(\d+(?:\.\d+)?)(?:\s+(\d+(?:\.\d+)?))?\s*$',ln,re.I)
                if m:points.append((float(m[1]),float(m[2])*1e-3,float(m[3]),float(m[4]) if m[4] else None,page,ln.strip()))
    if s['kind']=='D':
        pts=sorted(points)
        if len(pts)!=3 or len({x[2] for x in pts})!=1 or not all(0<i<5 and 0<v<2 for i,v,_,_ in pts):
            raise ValueError('PDF 的正向表格缺少三个同页单值 I–V 点，需核对曲线、温度与列标题')
        (i1,v1,*_),(im,vm,*_),(i2,v2,*_)=pts
        if not i1<im<i2 or not v1<vm<v2:raise ValueError('I–V 表格不单调')
        n=1.3;vt=8.617333262e-5*298.15
        rs=(v2-v1-n*vt*math.log(i2/i1))/(i2-i1)
        if rs<0 or v1<=rs*i1:raise ValueError('两点不适用于当前模型')
        Is=i1/math.expm1((v1-i1*rs)/(n*vt));native=f'.model GENERATED D (IS={Is:.14g} RS={rs:.14g} N=1.3 TNOM=25)'
        inner=['Df A K localD',native.replace('GENERATED','localD')]
        fixture=[f'Itest 0 out {im:.14g}','X1 out 0 '+s['name']]
        target=vm;metric='未参与拟合的中间电流点正向压降 / V'
        scope=f'按使用者确认的 25 ℃ 正向最大值表建包络，N=1.3；端点拟合 RS、IS，仅检查 {im:g} A 上限，未建模开关恢复'
        notes=[dict(page=x[2],quote=x[3],role='留出' if x==pts[1] else '拟合') for x in pts]
    elif s['kind']=='Q':
        curves=[x for x in points if x[3] and x[3]>=x[2]>1]
        if len(curves)!=1:raise ValueError('无法唯一识别对应增益组的 hFE 范围')
        vce,ic,lower,higher,page,quote=curves[0];pol=s['native'][0].split()[2]
        if (pol=='PNP')!=(ic<0) or vce*ic<=0:raise ValueError('PDF 工况和极性不符')
        bf=(lower+higher)/2
        native=f'.model GENERATED {pol} (BF={bf:g} IS=1e-15 TNOM=25)'
        inner=['Qf C B E localQ',native.replace('GENERATED','localQ')]
        # Servo on collector current, preserve stated collector-emitter voltage.
        fixture=[f'Vbias vcc 0 {vce:g}','Vsense col vcc 0',f'Bservo base 0 V=1e5*(I(Vsense)+{ic:g})',
                 'Vbase b base 0','X1 col b 0 '+s['name'],'Bgain out 0 V=abs(I(Vsense)/max(1e-15,abs(I(Vbase))))']
        target=bf;metric='手册偏置下 hFE';scope=f'在 VCE={vce:g} V、IC={ic:g} A 取增益范围 {lower:g}–{higher:g} 的中点；IS 为假设。饱和和动态未表征'
        notes=[dict(page=page,quote=quote,role='范围拟合')]
    else:raise ValueError('当前自动 PDF 多点拟合适用于明确的正向二极管表或 BJT 增益范围表')
    lib=[s['lib'][0],*inner,s['lib'][-1]]
    result=s|dict(native=[native],lib=lib,deck=['PDF check',*fixture,*lib,'.temp 25','.op','.end'],
                  vectors=['out'],measure='last',expected=target,metric=metric,scope=scope,
                  pdf_evidence=notes,pdf_sha256=hashlib.sha256(raw).hexdigest())
    check=evaluate(result)
    if s['kind']=='D':
        check['criterion']='0 < Vf <= PDF upper bound';check['passed']=0<check['actual']<=target
    return result,check
