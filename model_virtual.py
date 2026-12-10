"""Additional generic teaching devices; never marketed as catalog SKUs."""
import math
def num(value,default,lo,hi):
 if value in ('',None):return default
 try:t=float(value)
 except (TypeError,ValueError):raise ValueError('请输入数值')
 if not math.isfinite(t) or not lo<=t<=hi:raise ValueError(f'数值范围 {lo:g} 到 {hi:g}')
 return t
def pins(roles):
 return [dict(id=str(i+1),role=r,dx=-60 if i<(len(roles)+1)//2 else 60,dy=(i%((len(roles)+1)//2))*20-20) for i,r in enumerate(roles)]
def entry(key,title,cat,roles,value,scope,behavior):
 name='VIRTUAL-'+key
 return dict(category=cat,kind='Z',sku='',model=name,title=title,value=value,mpn='',scope=scope,behavior=[behavior],
             evidence='behavioral',implementation=key,pins=pins(roles),props={'symbolShape':'box'})
def catalog():
 return [
 entry('OR','或门',12,['A','B','OUT','VCC','GND'],'0','功能模型；使用 VCC 的一半作为阈值，不代表任何系列的延时或电流。','观察任一输入变高时输出为高。'),
 entry('NOR','或非门',12,['A','B','OUT','VCC','GND'],'0','功能模型；不含系列延时、ESD 和电源瞬态。','两路均为低时输出才为高。'),
 entry('XOR','异或门',12,['A','B','OUT','VCC','GND'],'0','功能模型；不含系列延时。','两路不相等时输出为高。'),
 entry('BUFFER','逻辑缓冲器',12,['IN','OUT','VCC','GND'],'0','功能模型，20 Ω 简化输出。不用于实物驱动能力评估。','观察数字电平再整形。'),
 entry('DECODER2','2 线—4 线高有效译码器',12,['A0','A1','EN','Y0','Y1','Y2','Y3','VCC','GND'],'0','功能模型，不含真实传播延时，只建议直流/瞬态分析。','使能时四路只有目标位为高。'),
 entry('COUNTER3','三位脉冲计数器',12,['CLK','CLR_N','Q0','Q1','Q2','VCC','GND'],'0','边沿级教学模型。低有效异步清零，缓慢电气传播为数值稳定服务。仅适合瞬态仿真。','在低有效清零后观察 Q0 / Q1 / Q2 分频与二进制计数。'),
 entry('SHIFT3','三位串入并出移位寄存器',12,['DATA','CLK','CLR_N','Q0','Q1','Q2','VCC','GND'],'0','边沿级教学模型。低有效清零，不校验真实建立、保持时间。仅适合瞬态仿真。','观察输入位在上升沿逐拍移入。'),
 entry('TEMP','线性温度传感器',13,['OUT','GND'],'25','理想传感器，数值栏填温度 °C；输出 0.5 V + 10 mV/°C，不是具体芯片数据。','把温度值从 25 改到 75，输出增加 0.5 V。'),
 entry('EFUSE','理想限流电子保险丝',15,['IN','OUT'],'0.5','示意限流模型，数值为 A。无自动重试或故障锁存；不用于过流/安全选型。','负载降低后电流趋近所设上限。'),
 entry('BATTERY','理想电池 / 直流源',16,['PLUS','MINUS'],'3.3','数值为 V；固定端电压，未模拟容量、老化和内阻。不要与工作台激励跨接同一对端子。','给电路供电，对比负载变化与电流。'),
 entry('ISOURCE','理想独立电流源',16,['PLUS','MINUS'],'0.001','数值为 A，正值表示电流从 PLUS 流向 MINUS；无合规电压限制。','按欧姆定律核对负载电压。'),
 entry('SIN','理想正弦电压源',16,['PLUS','MINUS'],'1','数值为峰值 V，频率固定为 1 kHz；若要改频率/相位也可用工作台函数发生器。','给滤波器施加 1 kHz 激励。'),
 entry('PULSE','理想脉冲源',16,['PLUS','MINUS'],'5','数值为高电平 V，固定 1 kHz / 50% 占空比。可改用工作台函数发生器细调参数。','用于数字边沿和启动演示。'),
 entry('ILOAD','理想电子负载',16,['PLUS','MINUS'],'0.01','数值为 A，低压软启动。不模拟真实电子负载的带宽及跨导。','改变吸收电流查看被测电源的输出变化。')]
def emit(row,index,nodes,value,mode):
 k=row['implementation'];n=list(nodes);s=str(index);out=[]
 def element(t,key,*a):out.append(' '.join((t+'zv'+s+key,*map(str,a))))
 def v(a,b):return f'V({a},{b})'
 def bn(k):return 'zv'+s+k
 if k in ('BATTERY','ISOURCE','SIN','PULSE','ILOAD','TEMP','EFUSE'):
  a,b=n
  if k=='BATTERY':element('V','dc',a,b,num(value,3.3,-100,100))
  elif k=='ISOURCE':element('I','dc',a,b,num(value,.001,-50,50))
  elif k=='SIN':element('V','sine',a,b,'DC 0 AC 1',f'SIN(0 {num(value,1,0,100):g} 1000)')
  elif k=='PULSE':element('V','p',a,b,f'PULSE(0 {num(value,5,0,100):g} 0 1u 1u 499u 1m)')
  elif k=='ILOAD':element('B','load',a,b,f'I={num(value,.01,0,50):g}*tanh(max(0,{v(a,b)})/0.02)')
  elif k=='TEMP':element('V','deg',a,b,0.5+.01*num(value,25,-50,150))
  elif k=='EFUSE':element('B','fuse',a,b,f'I=min(max(0,{v(a,b)})/0.1,{num(value,.5,.001,50):g})+{v(a,b)}*1e-10')
  return out
 power,ground=n[-2:]
 def hi(a):return f'({v(a,ground)}>0.5*max(0,{v(power,ground)}))'
 def bit(name,port,cond):
  target=bn('drv'+name);element('B','gate'+name,target,ground,f'V=(({cond}) ? max(0,{v(power,ground)}) : 0)');element('R','drv'+name,target,port,20)
 if k in ('OR','NOR','XOR','BUFFER'):
  a=n[0]
  if k=='BUFFER':bit('y',n[1],hi(a))
  else:
   b,o=n[1:3];terms=hi(a),hi(b)
   cond=f'({terms[0]} || {terms[1]})'
   if k=='NOR':cond='!'+cond
   elif k=='XOR':cond=f'({terms[0]} != {terms[1]})'
   bit('y',o,cond)
 elif k=='DECODER2':
  a,b,en,*ys=n[:-2]
  for i,y in enumerate(ys):
   cond=' && '.join([hi(en),(hi(a) if i&1 else '!'+hi(a)),(hi(b) if i&2 else '!'+hi(b))]);bit(str(i),y,cond)
 elif k in ('SHIFT3','COUNTER3'):
  if mode!='tran':raise ValueError(row['title']+' 请使用瞬态仿真')
  if k=='SHIFT3':data,clk,cl,*outs=n[:-2]
  else:clk,cl,*outs=n[:-2];data=None
  for i,actual in enumerate(outs):
   m,q,qb=map(bn,('m'+str(i),'q'+str(i),'qb'+str(i)))
   ck=clk if i==0 or k=='SHIFT3' else bn('qb'+str(i-1))
   inp=(data if i==0 else outs[i-1]) if k=='SHIFT3' else qb
   for t,j,phase,label in [(m,inp,'!'+hi(ck),'m'),(q,m,hi(ck),'q')]:
    name=label+str(i)
    element('C','cap'+name,t,ground,'1p');element('R','leak'+name,t,ground,'1T')
    clear='!'+hi(cl);level=f'(({clear}) ? 0 : (({hi(j)}) ? {v(power,ground)} : 0))'
    element('B','track'+name,t,ground,f'I=({v(t,ground)}-({level}))*((({phase}) || ({clear})) ? 0.02 : 0)')
   bit('a'+str(i),actual,hi(q));bit('b'+str(i),qb,'!'+hi(q))
 else:raise ValueError('未知理想元件')
 return out

