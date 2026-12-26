"""Two synthetic LCEDA-style pages plus explicit RC Lab bus membership."""
import json
from import_eprj3 import convert_esch2, make_document
from editor_topology import compile_document


def fixture():
    lines=[]
    def atom(kind,uid,**payload):
        lines.append(json.dumps(dict(type=kind,id=uid))+'||'+json.dumps(payload,ensure_ascii=False)+'|')
    atom('DOCHEAD','sym',docType='SYMBOL',uuid='connector')
    atom('META','META',title='Pin Header 1x3',docType=2)
    for i,y in enumerate((10,30,70)):
        atom('PIN','p'+str(i),partId='A',x=0,y=y)
        atom('ATTR','num'+str(i),parentId='p'+str(i),key='Pin Number',value=str(i+1))
    for n in (1,2):
        atom('DOCHEAD','page',docType='SCH_PAGE',uuid='fixture_'+str(n))
        atom('META','META',title='采集端' if n==1 else '显示端')
        atom('COMPONENT','conn',partId='A',x=50,y=0)
        atom('ATTR','ref',parentId='conn',key='Designator',value='J'+str(n))
        atom('ATTR','symbol',parentId='conn',key='Symbol',value='connector')
        atom('TEXT','note',x=5,y=50,value='采样数据 · 通道'+str(n),fontSize=10)
        atom('RECT','frame',dotX1=60,dotY1=-5,dotX2=110,dotY2=60,rotation=90)
        for i,y in enumerate((10,30)):
            key='D'+str(i)
            atom('WIRE',key,dots=[[0,y,50,y]])
            atom('PORT','port'+str(i),name=key,x=50,y=y)
        atom('WIRE','local',dots=[[0,70,50,70]])
        atom('NETLABEL','lbl',x=0,y=70,name='仅本页')
    stream=('\n'.join(lines)+'\n').encode()
    pages=convert_esch2(stream)
    # Bus definitions use the editor format. Do not infer a bus from a line crossing.
    for pg in pages:
        pg['buses']=[dict(id='data',a=[0,-10],b=[0,-80],members=['D0','D1'])]
        for i in (0,1):
            pg['labels'].append(dict(id='tap'+str(i),kind='bus',busId='data',name='D'+str(i),x=0,y=-20-40*i))
    return stream,make_document('跨页总线与旋转框',pages)


def evaluate():
    _,doc=fixture()
    g=compile_document(doc)
    return dict(pages=doc['pages'],wires=g['wires'],erc=g['erc'])
