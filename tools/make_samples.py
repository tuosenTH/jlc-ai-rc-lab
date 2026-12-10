"""Build ordinary V2 schematic projects with independent library/instance records."""
import base64
import gzip
import json
import sqlite3
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def encode(rows):
    text = '\n'.join(json.dumps(row, ensure_ascii=False) for row in rows)
    return 'base64' + base64.b64encode(gzip.compress(text.encode(), mtime=0)).decode()

def ident(name):
    return uuid.uuid5(uuid.NAMESPACE_URL, 'rc-lab/' + name).hex

def attr(i, parent, key, val, x=None, y=None):
    return ['ATTR', f'e{i}', parent, key, val, 0, int(x is not None), x, y, 0, 'font', 0]

STYLES = [['LINESTYLE','line',None,None,None,1,None],
          ['FONTSTYLE','font',None,None,None,8,None,None,None,None,1,0]]

def symbol(kind):
    rows = [['DOCTYPE','SYMBOL','1.1'],['HEAD',{'symbolType':2,'originX':0,'originY':0,'version':'0.13.0'}],
            *STYLES,['PART',kind+'.1',{'BBOX':[-20,-8,20,8]}],
            attr(1,'','Symbol',kind),attr(2,'','Designator',kind+'?')]
    if kind == 'R':
        rows.append(['RECT','e3',-10,5,10,-5,0,0,0,'line',0])
    else:
        for i, coords in enumerate([[-10,0,-2,0],[-2,-8,-2,8],[2,-8,2,8],[2,0,10,0]],3):
            rows.append(['POLY',f'e{i}',coords,0,'line',0])
    for i,(x,angle) in enumerate([(-20,0),(20,180)],1):
        pid = f'e{10*i}'
        rows.extend([['PIN',pid,1,None,x,0,10,angle,None,0,0,1],
                     attr(10*i+1,pid,'NUMBER',str(i)),attr(10*i+2,pid,'NAME',str(i))])
    return rows

def build(path, capacitance='100nF', highpass=False):
    if path.exists():
        raise FileExistsError(path)
    path.parent.mkdir(exist_ok=True, parents=True)
    db = sqlite3.connect(path)
    def insert(table, **values):
        marks = ','.join('?' for _ in values)
        db.execute(f"insert into {table} ({','.join(values)}) values ({marks})",tuple(values.values()))
    db.executescript((ROOT/'tools/v2-schema.sql').read_text())
    project, sch = ident(path.stem),ident(path.stem+'/sch')
    insert('db_versions',key='sqlite',value='0.0.4')
    insert('projects',uuid=project,name=path.stem,archive=0,content='',thumb='',ticket=1,
           boards=json.dumps([{'sch':sch,'name':'Board1'}]),default_sheet=ident(path.stem+'/page'))
    insert('schematics',uuid=sch,project_uuid=project,name='Schematic1',display_name='Schematic1',sheet_count=1,createtime=0,updatetime=0)
    rows = [['DOCTYPE','SCH','1.1'],['HEAD',{'originX':0,'originY':0,'version':'2','maxId':100}],*STYLES]
    for i,(kind,x,y,angle) in enumerate([('C' if highpass else 'R',120,200,0),('R' if highpass else 'C',210,150,90)],1):
        sid,did=ident('symbol/'+kind),ident('device/'+kind)
        common=dict(title=kind,display_title=kind,description='',ticket=1,project_uuid=project)
        insert('components',uuid=sid,docType=2,dataStr=encode(symbol(kind)),**common)
        insert('devices',uuid=did,symbol_type=2,**common)
        val=capacitance if kind=='C' else '1k'
        for key,v in [('Symbol',sid),('Designator',kind+'?'),('Value',val)]:
            insert('attributes',key=key,value=v,device_uuid=did)
        parent=f'e{i*10}'
        rows.extend([['COMPONENT',parent,kind+'.1',x,y,angle,0,{},0],attr(i*10+1,parent,'Symbol',sid),
                     attr(i*10+2,parent,'Device',did),attr(i*10+3,parent,'Designator',kind+('7' if highpass else '1'),x+5,y+12),
                     attr(i*10+4,parent,'Value',val,x+5,y-12)])
    for i,(net,lines) in enumerate([('IN',[[50,200,100,200]]),('OUT',[[140,200,210,200],[210,200,210,170],[210,200,265,200]]),('GND',[[210,130,210,100]])],3):
        parent=f'e{i*10}'
        rows.extend([['WIRE',parent,lines,'line',0],attr(i*10+1,parent,'NET',net,lines[0][0],lines[0][1]+4)])
    insert('documents',uuid=ident(path.stem+'/page'),title='p1',display_title='P1',description='',docType=1,
           dataStr=encode(rows),project_uuid=project,schematic_uuid=sch)
    db.commit()
    db.close()

if __name__=='__main__':
    for name,cap,hp in [('RC-lowpass','100nF',False),('RC-lowpass-200n','200nF',False),('RC-highpass','100nF',True)]:
        build(ROOT/'examples'/(name+'.eprj'),cap,hp)
