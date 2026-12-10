"""Hold out datasheet saturation limits, modeling the specified forced Ic and Ib."""
from pathlib import Path
import sys,json,hashlib
root=Path(__file__).resolve().parents[1];sys.path.insert(0,str(root))
from solver import solve_deck
from sheet_models import design
def audit():
    lab=root/'datasheet_lab';products={p['code']:p for p in json.loads((lab/'sources.json').read_text('utf8'))}
    # mA magnitudes and VCE(sat) maximum from the indicated pages.
    values=[('C2836082',1,500,50,.6),('C5372883',1,500,50,.6),('C3024454',2,10,1,.25),
            ('C3024454',2,50,5,.4),('C2992076',1,500,50,.6),('C717455',1,800,80,.5),
            ('C20069127',1,500,50,.6),('C50176457',1,100,5,.3),('C54934194',2,100,10,.30),('C7529039',2,50,5,.3)]
    out=[]
    for code,page,ic,ib,vmax in values:
        p=products[code];s=design(p);sign=-1 if 'PNP' in s['native'][0] else 1
        doc=root/'work/datasheets/pdf'/(code+'.pdf')
        lines=['Hold-out VCEsat @ forced IC and IB',f'Ic 0 col {sign*ic}m',f'Ib 0 base {sign*ib}m',
               'X1 col base 0 '+s['name'],*s['lib'],'.temp 25','.op','.end']
        v,_=solve_deck(lines,['col']);vout=abs(v['col'][0].real)
        out.append(dict(code=code,mpn=p['mpn'],source=p['pdf'],sha256=hashlib.sha256(doc.read_bytes()).hexdigest(),
                        page=page,IC_mA=sign*ic,IB_mA=sign*ib,max_V=vmax,actual_V=vout,within_upper_bound=vout<=vmax,
                        interpretation='仅检验该偏置下的上限。模型无专门饱和拟合，满足宽上限不能证明预测精度。'))
    (lab/'BJT饱和压降留出检验.json').write_text(json.dumps(out,ensure_ascii=False,indent=1),'utf8')
    return out
if __name__=='__main__':
    a=audit();print(len(a),sum(r['within_upper_bound'] for r in a))
