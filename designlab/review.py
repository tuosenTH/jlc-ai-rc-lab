"""Content-addressed review records. Approval is a separate, local human action."""
import copy
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from . import evidence
from .inventory import digest,identity,inventory,matches,pin_plan,source_revision,target,infer,norm
from .templates import TYPES,compile_model,trial


class Store:
    def __init__(self,folder=None):
        if folder is None:
            from sheet_service import saved_dir
            folder=saved_dir()/'review'
        self.folder=Path(folder)
        self.folder.mkdir(parents=True,exist_ok=True)
        self.path=self.folder/'history.sqlite3'
        with closing(self.connect()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS objects (id TEXT PRIMARY KEY, kind TEXT NOT NULL, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, design TEXT, version TEXT,
                        action TEXT, scope TEXT, created TEXT, actor TEXT, details TEXT);
                CREATE INDEX IF NOT EXISTS by_design ON events(design, id);
                CREATE INDEX IF NOT EXISTS by_version ON events(version, id);
                CREATE TABLE IF NOT EXISTS library (identity TEXT PRIMARY KEY, version TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS search (identity TEXT PRIMARY KEY, created REAL, report TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS prepared (design TEXT NOT NULL, part TEXT NOT NULL, revision TEXT NOT NULL,
                    version TEXT NOT NULL, report TEXT NOT NULL, PRIMARY KEY (design,part));
            """)

    def connect(self):
        return sqlite3.connect(self.path,timeout=10)

    def put(self,kind,data):
        key=digest([kind,data])
        with closing(self.connect()) as db,db:
            db.execute('INSERT OR IGNORE INTO objects VALUES (?,?,?)',
                       [key,kind,json.dumps(data,ensure_ascii=False,allow_nan=False)])
        return key

    def get(self,kind,key):
        if not isinstance(key,str):
            raise ValueError('请选择已经生成的记录')
        with closing(self.connect()) as db:
            row=db.execute('SELECT body FROM objects WHERE id=? AND kind=?',[key,kind]).fetchone()
        if not row:
            raise ValueError('未找到该版本，请重新试算')
        data=json.loads(row[0])
        if digest([kind,data])!=key:
            raise ValueError('记录指纹不一致，禁止复用')
        return data

    def record(self,design,version,action,scope,details=None,actor='本机用户'):
        with closing(self.connect()) as db,db:
            db.execute('INSERT INTO events(design,version,action,scope,created,actor,details) VALUES (?,?,?,?,?,?,?)',
                       [design,version,action,json.dumps(scope),evidence.now(),actor,json.dumps(details or {})])

    def history(self,design,limit=100):
        with closing(self.connect()) as db:
            rows=db.execute('SELECT id,version,action,scope,created,actor,details FROM events WHERE design=? ORDER BY id DESC LIMIT ?',
                            [design,limit]).fetchall()
        return [dict(id=n,version=v,action=a,scope=json.loads(scope),time=t,actor=actor,details=json.loads(d))
                for n,v,a,scope,t,actor,d in rows]

    def validation_history(self,part,limit=12,*,design=None):
        # Only immutable observations are reused. History never alters a candidate or grants an approval.
        ident=identity(part)
        key=digest(ident)
        with closing(self.connect()) as db:
            records=db.execute("""SELECT o.id,o.body,e.action,e.details,e.created,l.version
                FROM objects o LEFT JOIN events e ON e.id=(
                    SELECT MAX(id) FROM events WHERE version=o.id AND action IN ('approve','reject','defer','rollback'))
                LEFT JOIN library l ON l.identity=?
                WHERE o.kind='version' AND json_extract(o.body,'$.identity')=json(?)
                ORDER BY o.rowid DESC LIMIT ?""",(key,json.dumps(ident,ensure_ascii=False),max(1,min(25,limit)))).fetchall()
        summaries=[]
        for version,raw,action,details,created,saved in records:
            d=json.loads(raw)
            if digest(d['identity'])!=key or digest(['version',d])!=version:
                continue
            result=self.get('run',d['run'])['result']
            from .operating import revise_summary
            summaries.append(dict(version=version,kind=d['kind'],model=d['model']['name'],replacement=d.get('replacement'),
                last_decision=action,decision_time=created,in_library=saved==version,
                note=json.loads(details or '{}').get('reason','') if d['design']==design else '',
                findings=[x['reason'] for x in result.get('operating',[])],
                accuracy=result.get('accuracy') or revise_summary(result),conditions=len(result.get('operating',[])),
                params=d['params'],blocked=bool(d['blocked']),evidence=d.get('evidence')))
        return summaries

    def reusable(self,part):
        ident=identity(part)
        if not all(ident[k] for k in ('manufacturer','mpn','package','pins')):
            return None
        with closing(self.connect()) as db:
            row=db.execute('SELECT version FROM library WHERE identity=?',[digest(ident)]).fetchone()
        if row:
            draft=self.get('version',row[0])
            if draft['identity']!=ident:
                return None
            source=self.get('evidence',draft['evidence'])['entry'] if draft.get('evidence') else {}
            inherited={k:source[k] for k in ('limits','conditions','fit_point','identity_conflict','family_only',
                        'verified_rows','rows','conflicts','sku','assumed','url','sha256','grade','ai_receipt',
                        'confirmed_fields','identity_hit','source_query','bound_fields','unlocated_fields','conflict_fields',
                        'field_sources','rail_notes','corroboration','product_link','gain_band','assembly','pin_proof','network','recommendations') if k in source}
            params=dict(draft['params'])
            previous_warnings=source.get('warnings',[])
            if inherited.get('assembly'):
                # A reusable chip stores its own behavior. The previous board's components must never migrate.
                for key in inherited['assembly']['bench_fields']:
                    params.pop(key,None)
                    inherited.get('field_sources',{}).pop(key,None)
                inherited.pop('recommendations',None)
                previous_warnings=['外部元件值不随个人库跨图纸复用，已按当前原图重新提取。']
            return dict(**inherited,source='个人已审核库',kind=draft['kind'],params=params,mpn=ident['mpn'],
                        prior=row[0],warnings=list(dict.fromkeys([*previous_warnings,'复用需要本工程重新试算及签核。'])),evidence=draft['evidence'],
                        mapping=draft['plans'][draft['ids'][0]]['mapping'],feature=draft['feature'])

    def lookup(self,part,**args):
        import time
        ident=identity(part)
        from astra_reader import configured_profile
        research=bool(args.get('online') and args.get('ai'))
        from .citations import attached_public_link
        key=digest([16,configured_profile.get(),ident,infer(part),args.get('query'),bool(args.get('online')),bool(args.get('ai')),
                    part.get('value') if research else None,attached_public_link(part) if research else None]
                    +(['bjt-band-v1'] if research and infer(part) in ('Q','PNP') else []))
        report=None
        saved=self.reusable(part) if not args.get('query') else None
        if not args.get('refresh') and not saved:
            with closing(self.connect()) as db:
                row=db.execute('SELECT report FROM search WHERE identity=? AND created>?',[key,time.time()-86400]).fetchone()
            if row:
                report=json.loads(row[0])
                report['cached']=True
                if report.get('research'):
                    report['research']['cached']=True
        if report is None:
            if research:
                from .research import augment
                report=evidence.resolve(part,saved=saved,**(args|dict(ai=False)))
                report=augment(self,part,report,replacement=bool(args.get('query')),refresh=bool(args.get('refresh')))
            else:
                report=evidence.resolve(part,saved=saved,**args)
            partial=any(x['state'] in ('network','restricted') for x in report['log'])
            reusable_research=research and report.get('research',{}).get('state') in ('located','leads')
            if not saved and (not partial or reusable_research):
                with closing(self.connect()) as db,db:
                    db.execute('INSERT OR REPLACE INTO search VALUES (?,?,?)',[key,time.time(),json.dumps(report)])
        report['impact']='影响 '+part['ref']+' 及相连网络 '+'、'.join(part['nets'][:12])
        for item in report['entries']:
            item['id']=self.put('evidence',dict(identity=ident,entry=item,query=report['query'],replacement=bool(args.get('query'))))
        return report

    def upload(self,part,kind,payload,ai=False):
        ident=identity(part)
        doc=evidence.read_input(payload,kind,ident['mpn'],ai=ai)
        doc['id']=self.put('evidence',dict(identity=ident,entry=doc,replacement=False))
        return doc

    def snapshot(self,g):
        if g.get('review_original'):
            original=self.get('design',g['review_original'])
            if original.get('source_sha256')!=g.get('source_sha256'):
                raise ValueError('工程来源已变化，请重新导入')
            return original,g['review_original']
        return g,self.put('design',g)

    def preview(self,g,req):
        original,base=self.snapshot(g)
        p=target(original,req['part'])
        ids=req.get('ids') or [p['id']]
        if not isinstance(ids,list) or p['id'] not in ids or len(set(ids))!=len(ids):
            raise ValueError('请确认本次审核的实例列表')
        same=[v['id'] for v in matches(original,p)]
        if set(ids)-set(same):
            raise ValueError('批量范围含不同型号、封装、脚序或状态的实例')
        ids=[p['id']]+sorted(i for i in ids if i!=p['id'])
        kind=req.get('kind') or infer(p)
        if kind not in TYPES:
            raise ValueError('请选择支持的器件类型')
        source=None
        eid=req.get('evidence')
        entry={}
        replacement=''
        if eid:
            source=self.get('evidence',eid)
            if source['identity']!=identity(p):
                raise ValueError('资料不属于当前型号、封装和引脚版本')
            entry=source['entry']
            if entry['kind']!=kind:
                raise ValueError('资料与模型类型不同，请选择相同类别或重新提取')
            if source.get('replacement'):
                replacement=entry.get('mpn') or source['query'].get('mpn')
                if not replacement:
                    raise ValueError('请确认替代器件完整型号')
        if req.get('replacement'):
            replacement=norm(req['replacement'])
            if len(replacement)>100:
                raise ValueError('替代型号过长')
        if replacement and source and source.get('replacement') and norm(entry.get('mpn'))!=norm(replacement):
            raise ValueError('替代型号与所选资料不一致，请重新查找替代件。')
        feature=evidence.feature(req.get('feature',(entry.get('feature') or {}).get('text','')),ai=req.get('ai') is True)
        from .assembly import SCHEMES,scoped_issues
        plans={i:pin_plan(original,i,kind,req.get('mapping',entry.get('mapping')),replacement=replacement,
                          proof=entry.get('pin_proof')) for i in ids}
        risks=[x for plan in plans.values() for x in plan['problems']]
        neighborhood_data=None
        if kind in SCHEMES:
            from .package_circuit import neighborhood
            if entry.get('assembly'):
                from .assembly import refresh_externals
                refresh_externals(original,p,entry)
            neighborhood_data=neighborhood(original,p,kind,plans[p['id']],entry)
            if neighborhood_data and neighborhood_data.get('blocked'):
                risks.append(neighborhood_data['blocked'])
            for plan in plans.values():
                risks.extend(scoped_issues(kind,entry,plan))
            if len(ids)>1:
                risks.append('封装组合需逐位号核对实际外围，不允许跨位号批量绑定。')
            if replacement:
                risks.append('组合模型的封装替换需另建完整脚序和外围证据。')
            if entry.get('assembly') and entry.get('mapping')!=plans[ids[0]]['mapping']:
                risks.append('当前脚序与组合结构不符，请重新核对并生成。')
        warnings=[x for plan in plans.values() for x in plan['warnings']]
        warnings.extend(entry.get('warnings',[]))
        if entry.get('family_only') and not entry.get('vendor'):
            warnings.append('当前证据仅覆盖系列或参考行为。不能作为订货型号已验证的依据。')
        if entry.get('assembly') and entry.get('prior'):
            warnings.append('个人库只复用芯片内部模型，需要重新确认本工程外围元件及实测工况。')
        if entry.get('grade')=='default':
            risks.append('尚无型号数值。该类别演示不允许绑定，请补交资料、填写参数或选择替代件后重新试算。')
        if entry.get('grade')=='ai_lead' or entry.get('unlocated_fields'):
            unknown=set(entry.get('unlocated_fields',[]))-set(req.get('params') or {})
            if unknown:
                risks.append('以下字段尚无本机原文依据，请补交资料或逐项手动核对并填写。'+'、'.join(sorted(unknown)))
        if entry.get('conflict_fields') or entry.get('bound_fields'):
            unresolved=set(entry.get('conflict_fields',[])+entry.get('bound_fields',[]))-set(req.get('params') or {})
            if unresolved:
                risks.append('请逐项确认存在差异或仅有边界值的参数。'+'、'.join(
                    TYPES[kind]['fields'].get(k,{}).get('label',k) for k in sorted(unresolved)))
        if entry.get('identity_conflict') and replacement:
            risks.append('替代件身份冲突，请选择型号和公开料号一致的候选。')
        if kind=='DIODE_ARRAY' and not req.get('resolution','').strip():
            risks.append('阵列脚序需要在核对依据中注明当前制造商的内部连接图或用户确认的等效接法。')
        if kind=='JUMPER':
            if 'closed' not in req.get('params',{}):
                risks.append('请手动确认跳线装配状态。不要默认接通未知的电源域。')
            from chip_sections import rail
            voltages=[rail(n) for n in p['nets']]
            if req.get('params',{}).get('closed') and None not in voltages and len(set(voltages))>1:
                risks.append('跳线两侧存在不同标称电压，请核对电源域，禁止直接接通。')
        if not entry:
            warnings.append('使用类别默认或用户填写的假设。此记录不计入真实型号验证。')
        if entry.get('identity_conflict') and not str(req.get('resolution','')).strip():
            risks.append('完整型号与来源冲突，请先注明为何采用该等效版本，或补交已确认的资料。')
        if entry.get('conflicts'):
            warnings.extend(entry['conflicts'])
            if not str(req.get('resolution','')).strip() or not req.get('params'):
                risks.append('来源有冲突，请填写核对依据和覆盖参数，再重测。')
        if entry.get('sku') in ('C111205','C2836082') and entry.get('conflicts'):
            risks.append('已知手册反例尚未解决，请改用带独立验证的手册模型。')
        if replacement:
            warnings.append('仅在仿真副本中替代。需另核实实物封装、脚距、供电、散热、时序和外围要求。')
        if feature['text']:
            if feature['key'] in ('internal','bypass','ambiguous','adjustable') and kind in ('LDO','LDO_EN','BUCK','PMIC','REF'):
                risks.append('尚无允许外供的证据，不能创建可对外供电的稳压输出。')
            if feature['key']=='external':
                if kind not in ('LDO','LDO_EN','BUCK'):
                    risks.append('需要明确外供端口和稳压器结构，请选择相应的稳压模板。')
                elif not {'target','limit'}<=set(entry.get('params',{}))|set(req.get('params',{})):
                    risks.append('外供稳压必须明确输出电压、最大负载及对应引脚。')
            if feature['key']=='unsupported':
                warnings.append('该特性尚未实现，未改变模型结构。')
        values=entry.get('params',{}).copy()
        special=feature['changes'] if feature['suggested_kind']==kind else {}
        supplied=req.get('params',{})
        if not isinstance(supplied,dict):
            raise ValueError('参数表格式无效')
        if any(k in values and values[k]!=v for k,v in special.items()):
            warnings.append('用户特性与原始资料冲突，保留原资料并按修改后的版本试算。')
        picks=req.get('selected_options',{})
        if not isinstance(picks,dict):
            raise ValueError('候选参数的记录格式无效。')
        selection={}
        for key,idx in picks.items():
            options=entry.get('recommendations',{}).get(key,{}).get('choices',[])
            if type(idx)!=int or not 0<=idx<len(options) or supplied.get(key)!=options[idx]['value']:
                raise ValueError('所选来源与实际试算值不符，请重新选择。')
            selection[key]=options[idx]
        if neighborhood_data and not neighborhood_data.get('blocked'):
            import math
            for ext in neighborhood_data['components']:
                key=ext.get('field')
                if not key:
                    continue
                if key in supplied and type(supplied[key]) in (float,int) and not math.isclose(
                         supplied[key],ext['numeric'],rel_tol=1e-9,abs_tol=1e-20):
                    risks.append(f"台架改动了原图外围 {ext['ref']}，该改动不属于芯片模型。请恢复原值或在原图副本中另行修改后再绑定。")
                values[key]=ext['numeric']
                entry.setdefault('field_sources',{})[key]='原图 '+ext['ref']
        values.update(special)
        values.update(supplied)
        model=compile_model(kind,values,network=entry.get('network'))
        if entry.get('vendor') or (entry.get('spice') or {}).get('executable'):
            from .vendor import comparison,fetch,original as vendor_model
            if supplied:
                raise ValueError('原厂模型按原件保存。请切换到等效模板后编辑参数。')
            raw=fetch('TL072')
            model=vendor_model(raw)
            compare=comparison(raw)
            result=dict(case=compare['cases'][-1],comparison=compare,passed=True,qualification=compare['scope'])
        else:
            result=trial(kind,model=model)
            result.pop('model')
            from .qualification import qualify
            tests=qualify(model,entry)
            if kind in SCHEMES:
                from .package_checks import check_package
                tests.extend(check_package(model,entry))
                from .package_circuit import solve_slice
                result['circuit']=solve_slice(model,neighborhood_data)
            from .model_validation import validate_points
            tests.extend(validate_points(p,model,entry,replacement))
            result['checks']=tests
            if any(not x['passed'] and not x.get('unavailable') for x in tests):
                risks.append('模型在指定工况下偏离已给出的数值或范围。请核对单位、工作点或改用其他资料。')
                result['passed']=False
            if any(x.get('unavailable') for x in tests):
                risks.append('部分手册工作点没有得到可用结果，暂时不能验证这些指标。请复核测试条件、模型限流或结构。')
            if not result['passed']:
                result['qualification']='有数值复核未通过，保留原始参数与偏差，不能据此判断实际电路达标。'
            elif any(x.get('unavailable') for x in tests):
                result['qualification']='基础台架已求解，但手册条件未完全覆盖。'
            elif any(t.get('criteria',{}).get('independent') and t['passed'] for t in tests):
                result['qualification']='通过已列出的独立留出点，不外推到其他工况。'
            elif tests:
                result['qualification']='已回代指定工作点或等效模型公式。尚无独立型号精度验证。'
        from .operating import revise_summary,check_slice
        result['accuracy']=revise_summary(result)
        result['operating']=check_slice(p,kind,model,result) if not replacement else []
        params=model['params']
        sources={k:('用户覆盖' if k in supplied else '特性修订' if k in special else '工作点假设' if k in entry.get('assumed',[]) else entry.get('source','资料')
                    if k in entry.get('params',{}) else '模板假设') for k in params}
        sources.update({k:v for k,v in entry.get('field_sources',{}).items() if k in params and k not in supplied})
        for k,option in selection.items():
            sources[k]='本人选用 · '+option['source']
        if 'cpin' in sources and not entry.get('network'):
            sources['cpin']='本次未生成附加支路，参数不生效'
        bench=self.put('bench',dict(model=model['name'],kind=kind,analysis=TYPES[kind]['analysis'],
                                    fixture=result['case']['netlist'],scope=model['scope']))
        run=self.put('run',dict(bench=bench,result=result,solver=[s for s in result['case']['log'] if 'ngspice-' in s]))
        draft=dict(design=base,previous=g.get('review_bindings',{}),ids=ids,identity=identity(p),
                   requested=supplied,selected_options=picks,selected_sources=selection,assumptions='保持原件。任何近似、替代或依据不足只用于所选仿真副本。',
                   plans=plans,kind=kind,params=params,feature=feature,sources=sources,model=model,
                   blocked=list(dict.fromkeys(risks)),warnings=list(dict.fromkeys(warnings)),bench=bench,run=run,
                   replacement=replacement,evidence=eid,resolution=str(req.get('resolution',''))[:1000],
                   current=source_revision(g),refs=[target(original,i)['ref'] for i in ids])
        version=self.put('version',draft)
        self.record(base,version,'preview',ids,dict(kind=kind,refs=draft['refs']),actor='独立台架')
        return dict(version=version,draft=draft,result=result,entry=entry,available=same,
                    status='blocked' if risks else 'awaiting_review')

    def inspect(self,g,version):
        _,base=self.snapshot(g)
        d=self.get('version',version)
        if d['design']!=base:
            raise ValueError('该版本属于另一工程')
        proof=self.get('evidence',d['evidence'])['entry'] if d.get('evidence') else {}
        return dict(version=version,draft=d,entry=proof|({'id':d['evidence']} if d.get('evidence') else {}),
                    result=self.get('run',d['run'])['result'],
                    status='historical',bench=self.get('bench',d['bench']))

    def decide(self,g,req):
        original,base=self.snapshot(g)
        version=req['version']
        draft=self.get('version',version)
        ids=draft['ids']
        if draft['design']!=base or req.get('ids')!=ids or draft['current']!=source_revision(g) or draft['previous']!=g.get('review_bindings',{}):
            raise ValueError('原图、版本或作用范围已变化，请重新试算并审核。')
        if set(req)-{'project','version','ids','decision','ack','save','actor','expected','note'}:
            raise ValueError('确认时不得夹带参数或脚序改动，请重新试算。')
        action=req.get('decision')
        if action not in ('approve','reject','defer'):
            raise ValueError('请选择审核操作')
        with closing(self.connect()) as db:
            row=db.execute('SELECT action FROM events WHERE design=? AND version=? ORDER BY id DESC LIMIT 1',
                           [base,version]).fetchone()
        with closing(self.connect()) as db:
            newer=db.execute('SELECT scope FROM events WHERE design=? AND action=? AND id>('
              'SELECT MAX(id) FROM events WHERE design=? AND version=? AND action=?)',
              [base,'preview',base,version,'preview']).fetchall()
        if any(set(ids)&set(json.loads(r[0])) for r in newer):
            raise ValueError('这些实例已有更新的候选。旧版本仅供对比，需重测后重新确认。')
        if not row or row[0]!='preview':
            raise ValueError('该版本已处理，请重新预览。')
        actor=str(req.get('actor') or '本机用户')[:60]
        if action!='approve':
            self.record(base,version,action,ids,dict(reason=str(req.get('note',''))[:600]),actor)
            return g
        if req.get('ack')!=version or draft['blocked'] or not self.get('run',draft['run'])['result']['passed']:
            raise ValueError('缺少对应版本的本人确认或候选仍有阻断项。')
        if 'accuracy' not in self.get('run',draft['run'])['result']:
            raise ValueError('此草稿在精度检查升级前生成，请保留原版本并重新试算后再审核。')
        current=dict(g.get('review_bindings',{}))
        current.update(dict.fromkeys(ids,version))
        new=self.materialize(original,base,current)
        saved=bool(req.get('save'))
        if saved:
            ident=draft['identity']
            if not all(ident[k] for k in ('manufacturer','mpn','package','pins')) or draft['replacement'] or draft['model'].get('vendor'):
                raise ValueError('只有身份完整、非替代的可编辑模型可加入个人库。可单独绑定本工程。')
            with closing(self.connect()) as db,db:
                db.execute('INSERT OR REPLACE INTO library VALUES (?,?)',[digest(ident),version])
        self.record(base,version,'approve',ids,dict(refs=draft['refs'],library=saved,bindings=current,
                    reason=str(req.get('note',''))[:600]),actor)
        return new

    def materialize(self,original,base,bindings):
        new=copy.deepcopy(original)
        changed=set()
        versions={}
        for pid,version in bindings.items():
            if version not in versions:
                versions[version]=self.get('version',version)
            d=versions[version]
            if pid not in d['ids'] or d['design']!=base or d['blocked']:
                raise ValueError('模型签核与作用范围不一致')
            p=target(new,pid)
            plan=d['plans'][pid]
            model=d['model']
            if not model.get('vendor') and compile_model(d['kind'],d['params'],network=model.get('network'))!=model:
                raise ValueError('模板已升级，需要按新版重新试算。')
            selected=[plan['physical'][plan['mapping'][role]] for role in plan['ports']]
            oldpins=list(p.get('pin_numbers',[]))
            for ignored in plan.get('ignored',[]):
                net=plan['physical'][ignored]['net']
                if net in new.get('nets',[]) and all(net not in other['nets'] for other in new['parts'] if other is not p):
                    new['nets'].remove(net)
            p['nets']=[r['net'] for r in selected]
            p['pin_roles']=list(plan['ports'])
            p['pin_numbers']=[r['number'] for r in selected]
            p['pins']=[r['position'] or [p.get('x',0),p.get('y',0)] for r in selected]
            p['pending_roles']=[]
            p['kind']='X'
            p['model_type']='SUBCKT'
            p['review']=dict(version=version,source_ids=[r['id'] for r in selected],oldpins=oldpins,
                             kind=d['kind'],replacement=d['replacement'],params=d['params'],feature=d['feature'])
            p['generated']=dict(name=model['name'],subckt=model['lib'],native=[],scope=model['scope'],
                                sku=p.get('sku'),mpn=d['replacement'] or d['identity']['mpn'],
                                evidence_sha256=d['evidence'] or version,evidence=d['sources'],url='',pdf='')
            p['model_evidence']=dict(source='本机审核版本 '+version[:12],scope=model['scope'],grade='用户确认的试算模型')
            removed=set(p.get('unresolved',[]))
            changed.update(removed)
            p['unresolved']=[]
            new['erc']=[e for e in new.get('erc',[]) if not (e.get('objectId')==p.get('editorId',pid)
                        and e.get('code')=='unsupported-model' and e.get('message') in removed)]
        remaining={m for p in new['parts'] for m in p.get('unresolved',[])}
        new['issues']=[m for m in new.get('issues',[]) if m not in changed or m in remaining]
        new.update(review_original=base,review_bindings=bindings)
        new['simulation_sha256']=digest([base,bindings])
        return new

    def undo(self,g,version):
        original,base=self.snapshot(g)
        draft=self.get('version',version)
        bindings=dict(g.get('review_bindings',{}))
        if draft['design']!=base or not all(bindings.get(pid)==version for pid in draft['ids']):
            raise ValueError('仅能撤销当前仍在使用的完整版本，请先撤销后续修改。')
        for pid in draft['ids']:
            old=draft['previous'].get(pid)
            if old:
                bindings[pid]=old
            else:
                del bindings[pid]
        new=self.materialize(original,base,bindings) if bindings else copy.deepcopy(original)
        self.record(base,version,'rollback',draft['ids'],dict(bindings=bindings))
        return new

    def remember_search(self,g,report):
        # Only keep a primary, explicitly requested search. Never restore a replacement over the original part.
        row=report.get('prepared')
        if not row or not report.get('research'):
            return
        draft=self.get('version',row['version'])
        if draft.get('replacement') or row['part'] not in draft['ids']:
            return
        saved=self.put('research',report)
        with closing(self.connect()) as db,db:
            db.execute('INSERT OR REPLACE INTO prepared VALUES (?,?,?,?,?)',
                       [draft['design'],row['part'],source_revision(g),row['version'],saved])

    def pending(self,base,revision,part=None):
        # Handled, superseded and obsolete versions may still be read through history, not through active review.
        with closing(self.connect()) as db:
            query='SELECT part,version,report FROM prepared WHERE design=? AND revision=?'
            params=[base,revision]
            if part is not None:
                query+=' AND part=?'
                params.append(part)
            pending={pid:(version,report) for pid,version,report in db.execute(query,params)}
            if not pending:
                return {}
            recent={}
            for version,action,scope in db.execute('SELECT version,action,scope FROM events WHERE design=? ORDER BY id DESC',[base]):
                for pid in json.loads(scope):
                    if pid in pending and pid not in recent:
                        recent[pid]=(version,action)
                if len(recent)==len(pending):
                    break
        return {pid:key for pid,(v,key) in pending.items() if recent.get(pid)==(v,'preview')}

    def restored(self,g,pid):
        original,base=self.snapshot(g)
        p=target(original,pid)
        pending=self.pending(base,source_revision(g),pid)
        if pid not in pending:
            return None
        report=self.get('research',pending[pid])
        draft=self.get('version',report['prepared']['version'])
        if (pid not in draft['ids'] or draft['design']!=base or draft['identity']!=identity(p)
                or draft['current']!=source_revision(g)):
            return None
        if not draft['model'].get('vendor') and compile_model(draft['kind'],draft['params'],network=draft['model'].get('network'))!=draft['model']:
            return None
        if 'accuracy' not in self.get('run',draft['run'])['result']:
            report['prepared']['status']='blocked'
            report.setdefault('warnings',[]).append('历史草稿未运行新精度复核，请载入并重新试算。')
        return report|dict(restored=True)

    def context(self,g):
        original,base=self.snapshot(g)
        report=inventory(original)
        report['current']=source_revision(g)
        report['bindings']=g.get('review_bindings',{})
        report['prepared_ids']=list(self.pending(base,report['current']))
        report['history']=self.history(base)
        report['missing_current']=sum(1 for ids in report['groups'] for pid in ids if pid not in report['bindings'])
        for row in report['instances']:
            if row['id'] in report['bindings']:
                row['state']='reviewed'
        return report
