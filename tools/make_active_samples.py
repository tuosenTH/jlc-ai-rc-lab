"""Generate ordinary V2 projects with a visually wired semiconductor signal path."""
import sqlite3
from make_samples import ROOT, STYLES, attr, build, encode, ident, symbol

def library_symbol(kind):
    if kind=='R':return symbol('R')
    rows=[['DOCTYPE','SYMBOL','1.1'],['HEAD',{'symbolType':2,'originX':0,'originY':0,'version':'0.13.0'}],
          *STYLES,['PART',kind+'.1',{'BBOX':[-20,-20,20,20]}],attr(1,'','Symbol',kind),attr(2,'','Designator',kind+'?')]
    if kind=='D':
        points=[[-10,0,-6,0],[-6,-7,6,0,-6,7,-6,-7],[6,-7,6,7],[6,0,10,0]]
        pins=[('K','1',20,0,180),('A','2',-20,0,0)]
    else:
        points=[[-10,0,-5,0],[-5,-11,-5,11],[-5,5,20,10],[-5,-5,20,-10]]
        pins=[('B','1',-20,0,0),('E','2',20,-20,90),('C','3',20,20,270)]
    for i,poly in enumerate(points,3):rows.append(['POLY',f'e{i}',poly,0,'line',0])
    for i,(name,num,x,y,angle) in enumerate(pins,1):
        pid=f'e{10*i}'
        rows.extend([['PIN',pid,1,None,x,y,10,angle,None,0,0,1],
                     attr(10*i+1,pid,'NUMBER',num),attr(10*i+2,pid,'NAME',name)])
    return rows

def generate(name,model):
    path=ROOT/'examples'/(name+'.eprj')
    build(path)
    diode=model=='GENERIC-SI-DIODE'
    pnp=model=='GENERIC-PNP-1'
    if diode:
        parts=[('D1',model,105,200,0),('R1','1k',200,145,90)]
        wires={'IN':[[45,200,85,200]],'OUT':[[125,200,200,200,200,165],[200,200,250,200]],'GND':[[200,125,200,100]]}
    else:
        parts=[('R1','100k',100,200,0),('Q1',model,175,200,0),('R2','2k',195,265,90)]
        wires={'IN':[[40,200,80,200]],'BASE':[[120,200,155,200]],'OUT':[[195,220,195,245],[195,230,245,230]],
               ('VCC' if pnp else 'GND'):[[195,180,195,145]],('GND' if pnp else 'VCC'):[[195,285,195,312]]}
    db=sqlite3.connect(path)
    with db:
        project=db.execute('select uuid from projects').fetchone()[0]
        for t in ['components','devices','attributes']:db.execute('delete from '+t)
        sheet=[['DOCTYPE','SCH','1.1'],['HEAD',{'originX':0,'originY':0,'version':'2','maxId':300}],*STYLES]
        for i,(ref,value,x,y,angle) in enumerate(parts,1):
            k=ref[0];sid,did=ident('symbol/'+k),ident('device/'+ref+value)
            db.execute('insert or ignore into components(uuid,title,display_title,description,ticket,project_uuid,docType,dataStr) values(?,?,?, ?,1,?,2,?)',
                       (sid,k,k,'',project,encode(library_symbol(k))))
            db.execute('insert into devices(uuid,title,display_title,description,ticket,project_uuid,symbol_type) values(?,?,?,?,1,?,2)',(did,value,value,'',project))
            base=i*10;parent=f'e{base}'
            sheet.extend([['COMPONENT',parent,k+'.1',x,y,angle,0,{},0],attr(base+1,parent,'Symbol',sid),
                          attr(base+2,parent,'Device',did),attr(base+3,parent,'Designator',ref,x+5,y+10),attr(base+4,parent,'Value',value,x+5,y-12)])
            for key,v in [('Symbol',sid),('Value',value),('Designator',k+'?')]:
                db.execute('insert into attributes values(?,?,?)',(key,v,did))
        for i,(net,paths) in enumerate(wires.items(),10):
            parent=f'e{i*10}'
            sheet.extend([['WIRE',parent,paths,'line',0],attr(i*10+1,parent,'NET',net,paths[0][0],paths[0][1]+5)])
        db.execute('update documents set dataStr=? where docType=1',(encode(sheet),))
    db.close()

if __name__=='__main__':
    for pair in [('Diode-rectifier','GENERIC-SI-DIODE'),('BJT-common-emitter','GENERIC-NPN-1'),('BJT-PNP','GENERIC-PNP-1')]:
        generate(*pair)
