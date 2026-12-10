"""Independent point checks using published limits, with calibration points identified."""
from pathlib import Path
import hashlib,json,math,sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from solver import solve_deck
from sheet_models import design
base=ROOT/'datasheet_lab'
ps={p['code']:p for p in json.loads((base/'sources.json').read_text('utf8'))}
results=[]
def point(code,pg,metric,refs,lib,fixture,measure,target,condition,kind):
    p=ps[code];pdf=ROOT/'work/datasheets/pdf'/(code+'.pdf')
    source=json.loads(pdf.with_suffix('.json').read_text('utf8'))
    text=' '.join(source[pg-1].split())
    for quote in refs:
        if quote not in text:raise ValueError(quote+' missing')
    vec,_=solve_deck(['PDF limit test',*fixture,*lib,'.temp 25','.op','.end'],[measure])
    actual=vec[measure][-1].real; passed=actual>=target[0] and (target[1] is None or actual<=target[1])
    results.append(dict(code=code,mpn=p['mpn'],pdf=p['pdf'],sha256=hashlib.sha256(pdf.read_bytes()).hexdigest(),
                        page=pg,quote=refs,metric=metric,condition=condition,interval=target,actual=actual,passed=passed,stage=kind))
    return passed
def run():
    c='C111205';s=design(ps[c]);lib=s['lib'];name=s['name']
    fixture=['Itest 0 out 10m','X1 out 0 '+name]
    quote=['IF =10 mA','0.45']
    point(c,2,'正向压降 / V',quote,lib,fixture,'out',[0,.45],'10 mA，25 ℃，手册最大值','商城单点模型的留出检验')
    # Fit a maximum-envelope surrogate at 0.1 and 250 mA. 10 mA is held out.
    vt=8.617333262e-5*298.15; n=1.3;i1,i2=.0001,.25;v1,v2=.25,1
    rs=(v2-v1-n*vt*math.log(i2/i1))/(i2-i1)
    Is=i1/math.expm1((v1-i1*rs)/(n*vt))
    lib=[f'.subckt {name} A K','Dfit A K localD',f'.model localD D(IS={Is:.12g} N={n} RS={rs:.12g} TNOM=25)','.ends '+name]
    accepted=point(c,2,'正向压降 / V',quote+['IF = 0.1 mA','IF =250 mA'],lib,fixture,'out',[0,.45],
                   '拟合 0.1/250 mA 最大值，独立检查 10 mA 最大值','两点拟合后的留出检验')
    if accepted:(base/'parts'/c/'pdf-forward-envelope.lib').write_text('\n'.join(lib)+'\n','ascii')
    c='C2836082';s=design(ps[c])
    # Fix Ic and Vce; sense required Ib through a feedback controlled base source.
    def check_bf(target_bf,stage):
        lib=[f".subckt {s['name']} C B E",'Q1 C B E localQ',f'.model localQ PNP(BF={target_bf} IS=1e-15 TNOM=25)',f".ends {s['name']}"]
        for ic,interval,key in [(.05,[200,350],'hFE(1)'),(.5,[50,None],'hFE(2)')]:
            # sweep-free servo: base voltage driven by collector-current error
            fix=['Vbias vcc 0 -1','Vsense col vcc 0',f'Bservo base 0 V=1e5*(I(Vsense)+{ic})','Vbase b base 0',
                 'X1 col b 0 '+s['name'],'Bgain out 0 V=abs(I(Vsense)/max(1e-15,abs(I(Vbase))))']
            # With PNP, conventional collector terminal current is negative; Vsense observes positive.
            fix[2]=f'Bservo base 0 V=1e5*(I(Vsense)-{ic})'
            point(c,1,'hFE',[key,'200 350','-500mA'],lib,fix,'out',interval,
                  f'|Ic|={ic:g} A，VCE=-1 V，25 ℃'+('，只核下限' if ic==.5 else ''),stage)
        return lib
    check_bf(120,'商城 BF 与手册范围交叉检验')
    refined=check_bf(275,'50 mA 增益范围内取中点，另核 500 mA 下限')
    (base/'parts'/c/'pdf-static-gain.lib').write_text('\n'.join(refined)+'\n','ascii')
    (base/'手册交叉检验.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),'utf8')
    print([(p['code'],p['stage'],round(p['actual'],4),p['passed']) for p in results])
if __name__=='__main__':run()
