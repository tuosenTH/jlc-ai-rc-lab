"""TS3315A candidate generated from an audited physical pin map, not from downloaded code."""
import math
from solver import solve_deck
from recover_models import models,bundled
SKU='C412367'
def from_verified_switch(p):
 row=models()[SKU]
 obj=bundled(row)
 # Re-solve both states from the same model used for production, on one independent jig.
 name=obj['name'];ports=row['ports'];case=row['scope']
 def test(state):
  lines=['TS3315A verified static contact test','VCC v 0 5','Rpull v sense 1000',
         f'Xsw sense sense 0 0 0 {name} PRESSED={state}',
         *obj['subckt'],'.op','.end']
  vec,_=solve_deck(lines,['sense'])
  return float(vec['sense'][-1].real)
 free,press=test(0),test(1)
 passed=math.isfinite(free) and math.isfinite(press) and free>4.99 and 0<=press<.01
 measured={**row.get('evidence',{}),'松开输出 / V':f'{free:.9g}','按下输出 / V':f'{press:.9g}'}
 s={'kind':'X','name':name,'lib':obj['subckt'],'native':[],'ports':ports,'pin_roles':row['pin_roles'],'switch_control':True,
    'scope':case+' 工作台可把按键状态设为 0（松开）或 1（按下）。',
    'metric':'5 V 经 1 kΩ 上拉、闭合时对地的静态工况；指标为松开与按下的输出电压差 / V',
    'expected':5,'evidence':measured,
    'handbook_notice':'使用已核对的首韩同料号公开手册和原工程焊盘分组；没有再从报 403 的链接下载。不拟合抖动波形或机械寿命。'}
 return {'product':p,'spec':s,'check':{'passed':passed,'actual':free-press,'tolerance':.01,'points':2},
         'reader':{'model':'未调用','decision':'已有精确料号的手册与物理端口证据，按明确接点工况验证。'}}

