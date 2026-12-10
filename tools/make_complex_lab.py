"""Generate all six net-labelled EasyEDA Pro V2 schematic projects. This script does not test or simulate."""
import argparse,json,sqlite3,tempfile
from collections import Counter
from pathlib import Path
from make_samples import ROOT,STYLES,attr,build,encode,ident,symbol
from make_active_samples import library_symbol

D='1N4148W'
Q='MMBT3904'
def r(value,a,b):return ('R',value,a,b)
def c(value,a,b):return ('C',value,a,b)
def d(a,k,model=D):return ('D',model,a,k)
def q(b,e,cl):return ('Q',Q,b,e,cl)
CASES=[]
def add(key,title,count,settings,parts,measure):
    CASES.append(dict(key=key,title=title,count=count,settings=dict(input='IN',output='OUT',ground='GND',**settings),parts=parts,measure=measure))
add('10A-twin-T-notch','双 T 陷波器',10,dict(analysis='ac',start=100,stop=10000),[
 r('22','IN','T_IN'), r('10k','T_IN','R_MID'),r('10k','R_MID','T_OUT'),c('20nF','R_MID','GND'),
 c('10nF','T_IN','C_MID'),c('10nF','C_MID','T_OUT'),r('5k','C_MID','GND'),
 r('1M','T_OUT','GND'),c('1uF','T_OUT','OUT'),r('1M','OUT','GND')
 ],'三频点比较：1.59 kHz 附近抑制，100 Hz 和 10 kHz 通过。')
add('10B-envelope-detector','二极管包络检波',10,dict(analysis='tran',wave='sin',hz=10000,amplitude=2,bias=0,cycles=20),[
 c('1uF','IN','AC_IN'),r('470k','AC_IN','GND'),r('100','AC_IN','D_IN'),d('D_IN','PEAK'),
 c('10nF','PEAK','GND'),r('330k','PEAK','GND'),r('10k','PEAK','FT'),c('10nF','FT','GND'),
 r('1k','FT','OUT'),r('1M','OUT','GND')
 ],'10 kHz 正弦生成近直流包络，观察末周期平均电平及纹波。')
add('20A-bjt-audio-amplifier','两级共射音频放大器',20,dict(analysis='ac',start=10,stop=100000,supply='VCC',supply_V=9),[
 r('600','IN','SRC'),c('4.7uF','SRC','B1'),
 r('68k','VCC','B1'),r('15k','B1','GND'),q('B1','E1','C1'),r('3.3k','VCC','C1'),
 r('220','E1','E1_LOW'),r('680','E1_LOW','GND'),c('47uF','E1_LOW','GND'),
 c('2.2uF','C1','X2'),r('1k','X2','B2'),r('68k','VCC','B2'),r('15k','B2','GND'),
 q('B2','E2','C2'),r('3.3k','VCC','C2'),r('220','E2','E2_LOW'),r('680','E2_LOW','GND'),
 c('47uF','E2_LOW','GND'),c('10uF','C2','OUT'),r('22k','OUT','GND')
 ],'9 V 供电下测 1 kHz 小信号增益和相位；不等于大信号不削顶。')
shape=[r('4.7k','IN','OUT'),r('100k','OUT','GND')]
for sign in ['P','N']:
    for n,res in [(1,'8.2k'),(2,'4.7k'),(3,'2.2k')]:
        chain=['OUT',*[f'{sign}{n}_{k}' for k in range(1,n+1)]]
        shape.extend(d(a,b) if sign=='P' else d(b,a) for a,b in zip(chain,chain[1:]))
        shape.append(r(res,chain[-1],'GND'))
add('20B-diode-compressor','对称三段二极管软压缩',20,dict(analysis='dc',dc_start=-5,dc_stop=5),shape,
    '直流扫描比较零点附近增益、大信号增益和正负对称性。')
add('30A-bjt-schmitt','三管施密特整形器',30,dict(analysis='tran',wave='sin',hz=80,amplitude=2.9,bias=3,cycles=4,supply='VCC',supply_V=5),[
 r('2.2k','IN','F1'),c('2.2nF','F1','GND'),r('2.2k','F1','F2'),c('2.2nF','F2','GND'),
 d('GND','F2'),d('F2','VR'),r('18k','F2','B1'),r('39k','B1','GND'),r('160k','FB','B1'),
 r('100','VCC','VR'),c('1uF','VR','GND'),q('B1','E12','C1'),
 r('5.6k','VR','C1'),r('15k','C1','B2'),r('33k','B2','GND'),q('B2','E12','C2'),
 r('6.8k','VR','C2'),r('820','E12','GND'),r('1k','C2','FB'),c('330pF','FB','GND'),
 r('4.7k','C2','B3'),r('150k','B3','GND'),r('220','VCC','PBUF'),q('B3','EBUF','PBUF'),
 r('6.8k','EBUF','GND'),r('330','EBUF','OFILT'),c('4.7nF','OFILT','GND'),
 r('220','OFILT','OUT'),c('2.2nF','OUT','GND'),r('100k','OUT','GND')
 ],'正弦升/降沿分别取输出中点的输入电压，验证滞回和输出电平摆幅。')
mult=[r('33','IN','AC0')]
for k in range(1,7):
    ac=f'AC{k}';rail=f'DC{k}'
    prevac=f'AC{k-1}';prevdc=f'DC{k-1}' if k>1 else 'GND'
    mult.extend([c('220nF',prevac,ac),d(prevdc,ac,'BAT54'),d(ac,rail,'BAT54'),c('47nF',prevdc,rail)])
mult.extend([r('1k','DC6','FILT1'),c('10nF','FILT1','GND'),r('2.2k','FILT1','OUT'),c('4.7nF','OUT','GND'),r('2.2M','OUT','GND')])
add('30B-six-stage-multiplier','六级二极管电容倍压链',30,dict(analysis='tran',wave='sin',hz=1000,amplitude=3,bias=0,cycles=20),mult,
    '在 3 V 峰值输入下比较第 5 周期与末周期的输出电平，确认充电上升和倍压；不将 20 周期称为稳态。')

PINS={'R':[(-20,0,-66),(20,0,66)],'C':[(-20,0,-66),(20,0,66)],
      'D':[(-20,0,-66),(20,0,66)],'Q':[(-20,0,-66),(20,-20,66),(20,20,66)]}
def build_sheet(path,case):
    # Use the app's canonical V2 schema and the same symbols as its shipped examples.
    build(path)
    db=sqlite3.connect(path)
    try:
        with db:
            project=db.execute('select uuid from projects').fetchone()[0]
            for table in ('components','devices','attributes'):db.execute('delete from '+table)
            sheet=[['DOCTYPE','SCH','1.1'],['HEAD',{'originX':0,'originY':0,'version':'2','maxId':9990}],*STYLES]
            installed=set();refs=Counter()
            for i,(kind,val,*nets) in enumerate(case['parts'],1):
                x=110+((i-1)%5)*184;y=650-((i-1)//5)*104
                ref=kind+str(refs[kind]+1);refs[kind]+=1
                sid,did=ident('complex-symbol/'+kind),ident(case['key']+'/'+ref+'/device')
                if kind not in installed:
                    shape=library_symbol(kind) if kind in ('D','Q') else symbol(kind)
                    db.execute('insert into components(uuid,title,display_title,description,ticket,project_uuid,docType,dataStr) values(?,?,?,?,1,?,2,?)',
                               (sid,kind,kind,'',project,encode(shape)))
                    installed.add(kind)
                db.execute('insert into devices(uuid,title,display_title,description,ticket,project_uuid,symbol_type) values(?,?,?,?,1,?,2)',
                           (did,val,val,'',project))
                for key,v in [('Symbol',sid),('Value',val),('Designator',kind+'?')]:
                    db.execute('insert into attributes values(?,?,?)',(key,v,did))
                b=i*20;parent=f'e{b}'
                sheet.extend([['COMPONENT',parent,kind+'.1',x,y,0,0,{},0],attr(b+1,parent,'Symbol',sid),
                              attr(b+2,parent,'Device',did),attr(b+3,parent,'Designator',ref,x-7,y+15),
                              attr(b+4,parent,'Value',val,x-18,y-14)])
                for j,((px,py,ex),net) in enumerate(zip(PINS[kind],nets,strict=True)):
                    w=b+5+j*2;pid=f'e{w}';y0=y+py
                    sheet.extend([['WIRE',pid,[[x+ex,y0,x+px,y0]],'line',0],attr(w+1,pid,'NET',net,x+ex-5,y0+7)])
            db.execute('update documents set dataStr=? where docType=1',(encode(sheet),))
    finally:db.close()

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--out',type=Path,default=ROOT/'examples'/'complex-lab')
    out=ap.parse_args().out.resolve()
    if out.exists():raise FileExistsError(out)
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent,prefix='complex-lab-stage-') as tmp:
        target=Path(tmp)/out.name;target.mkdir()
        for case in CASES:build_sheet(target/(case['key']+'.eprj'),case)
        (target/'settings.json').write_text(json.dumps([{k:v for k,v in x.items() if k!='parts'} for x in CASES],
                                                      ensure_ascii=False,indent=2),encoding='utf8')
        target.rename(out)
    print(out)
    for case in CASES:print(f"{case['count']:2} | {case['key']}.eprj | {case['title']}")
if __name__=='__main__':main()
