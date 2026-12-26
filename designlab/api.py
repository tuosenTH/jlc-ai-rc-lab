"""Bounded worker for the review workbench. Solvers run outside the HTTP process."""
import json
import sys
from .inventory import target,pin_plan,source_revision
from .templates import catalog,trial
from .review import Store

WRITES={'decide','undo'}


def operate(action,g,req,store=None):
    from astra_reader import configured_profile
    token=configured_profile.set(req.get('configured') is True)
    try:
        return _operate(action,g,req,store)
    finally:
        configured_profile.reset(token)


def _operate(action,g,req,store):
    if action in ('board_scan','board_run','board_extract'):
        from .board_dc import action as board_action
        return board_action(action,g,req)
    if action.startswith('pin_') and action in ('pin_example','pin_parts','pin_pages','pin_ai','pin_bind','pin_solve'):
        from .pin_lab import action as pin_action
        return pin_action(action,g,req)
    if action=='dynamic_replay':
        from .dynamic_suite import run_registered
        return run_registered(req)
    if action=='catalog':
        return dict(types=catalog())
    if action=='fixture':
        return trial(req['kind'],req.get('params'))
    if action=='vendor':
        from .vendor import comparison,fetch
        return comparison(fetch('TL072'))
    if action=='feature':
        from .evidence import feature
        return feature(req['feature'],ai=req.get('ai') is True)
    if not g or g.get('pcb') or 'parts' not in g:
        raise ValueError('请回到主工作台导入原理图，再打开设计验证。')
    from .experiments import DYNAMIC
    if action in DYNAMIC:
        from .experiments import run
        return run(g, action, req, store=store)
    if isinstance(req.get('project'),str) and req['project'].startswith('study:'):
        from .static_studies import StudyEvidence
        store=StudyEvidence(g)
    if action=='study_save':
        from .static_studies import Shelf
        return Shelf().action(action,req,g,confirmed=True,store=store)
    if action=='static_select':
        from .static_select import search
        return search(g,req,store)
    if action in ('static_matrix','static_profiles'):
        from .static_matrix import operate as matrix
        return matrix(action,g,req,store)
    if action in ('static_review','static_trial','static_review_ai'):
        from .static_review import operate as review_static
        return review_static(action,g,req,store)
    if action=='static_purpose':
        from .static_purpose import advice
        return advice(g,req)
    if action=='static_compare':
        from .static_loads import compare
        return compare(g,req,store)
    if action=='static_regulation':
        from .static_regulation import run as regulate
        return regulate(g,req,store)
    if action=='static_meter':
        from .static_meter import build
        return build(g,req,store)
    if action=='static_coverage':
        from .static_coverage import report
        return report(g,req,store)
    if action=='static_record':
        from .current_models import make_record
        return make_record(g,req,store)
    if action=='static_extract':
        from .current_models import extract
        return extract(g,req)
    if action=='static_supply':
        from .static_supply import report
        return report(g,req,store)
    if action=='static_loads':
        from .static_loads import lookup
        return lookup(g,req,store or Store())
    if action in ('static_plan','static_run','static_advice'):
        from .static_plan import plan,advise
        from .static_dc import run
        if action=='static_plan':return plan(g)
        if action=='static_advice':return advise(g,req)
        result=run(g,req,store=store)
        if req.get('drawing') is True:
            from .dc_drawing import drawing
            result['drawing']=drawing(g,result)
        return result
    store=store or Store()
    if action=='measurement':
        from .calibration import upload,events
        report=upload(store,req)
        if report['meta']['value_unit']=='logic':
            report['events']=events(store.get('measurement',report['id']))
        return report
    if action=='firmware':
        from .firmware import install_image
        return install_image(store,req)
    if action=='context':
        ctx=store.context(g)
        ctx.update(types=catalog(),sheet=g.get('sheet'),page_names=g.get('editorPageNames',{}))
        return ctx
    original,base=store.snapshot(g)
    if action in ('plan','step','compare'):
        from .intent import propose,execute_step,compare_runs
        return dict(plan=propose,step=execute_step,compare=compare_runs)[action](g,req,store)
    if action=='boundary':
        from .local import describe
        return describe(g,req)
    if action=='history':
        return store.inspect(g,req['version'])
    if action=='quality':
        return dict(history=store.validation_history(target(original,req['part']),design=base),
                    scope='按器件身份列出最近 12 个版本。仅展示本工程的审核备注。历史决定不代表本次授权，复用前仍需重新试算和审核。')
    if action in ('find','prepare'):
        part=target(original,req['part'])
        if action=='find' and req.get('restore') is True and not req.get('query') and not req.get('online'):
            saved=store.restored(g,req['part'])
            if saved:
                return saved
        args=dict(query=req.get('query',''),online=req.get('online') is True,refresh=req.get('refresh') is True)
        try:
            report=store.lookup(part,**args,ai=req.get('ai') is True)
        except (ValueError,OSError,RuntimeError) as e:
            if req.get('ai') is not True:
                raise
            fallback=store.lookup(part,**args,ai=False)
            fallback['warnings'].append('AI 选择未完成，保留规则提取的来源。'+str(e)[:140])
            report=fallback
        if not req.get('query') and any(e.get('assembly') and e.get('prior') for e in report['entries']):
            from .assembly import refresh_externals
            from .package_circuit import neighborhood
            from .inventory import identity
            for e in report['entries']:
                if e.get('assembly') and e.get('prior'):
                    refresh_externals(original,part,e)
                    plan=pin_plan(original,part['id'],e['kind'],e.get('mapping'),proof=e.get('pin_proof'))
                    context=neighborhood(original,part,e['kind'],plan,e)
                    for ext in (context or {}).get('components',[]):
                        if ext['field']:
                            e['params'][ext['field']]=ext['numeric']
                            e.setdefault('field_sources',{})[ext['field']]='原图 '+ext['ref']
                    e['id']=store.put('evidence',dict(identity=identity(part),entry={k:v for k,v in e.items() if k!='id'},
                                                      query=report['query'],replacement=False))
        if report.get('research') and not req.get('query'):
            from .research import contextualize
            contextualize(store,original,part,report)
        if action=='prepare' and report.get('research'):
            from .assembly import prepare_choices
            prepare_choices(store,original,part,report,read_pins=bool(req.get('pin_ai') is True and
                req.get('online') is True and req.get('ai') is True),refresh=req.get('refresh') is True,
                replacement=bool(req.get('query')))
        if action=='prepare':
            options=[x for x in report['entries'] if x.get('vendor') or x.get('params')]
            if report.get('research') and not req.get('query'):
                from .inventory import infer,identity,norm
                if norm(part.get('value')) in ('NC','DNP','DNI','N/C'):
                    report['draft_error']='图中标注未装配或不接。请先确认装配状态，不自动接入元件。'
                    return report
                if not options:
                    kind=infer(part)
                    demo=dict(grade='default',source='类别默认演示 · 无型号依据',kind=kind,params={},
                        mpn=identity(part)['mpn'],warnings=['全部数值为可编辑假设，不代表当前型号。'])
                    demo['id']=store.put('evidence',dict(identity=identity(part),entry=demo.copy(),query=report['query'],replacement=False))
                    report['entries'].append(demo)
                    options=[demo]
            attempts=[]
            for entry in options[:5]:
                try:
                    args=dict(part=part['id'],kind=entry['kind'],evidence=entry['id'])
                    candidate=store.preview(g,args)
                    data=candidate['draft']
                    report['prepared']=dict(version=candidate['version'],status=candidate['status'],
                        evidence=entry['id'],kind=entry['kind'],blocked=data['blocked'],grade=entry.get('grade','catalog'),
                        assembled=bool(entry.get('assembly')),pins=data['plans'][part['id']]['audit']['matched'],
                        part=part['id'],refs=data['refs'],passed=candidate['result']['passed'],
                        fixture_only=data['model'].get('fixture_only',False),samples=candidate['result']['case']['metrics'].get('samples'))
                    break
                except (ValueError,KeyError,RuntimeError,ArithmeticError) as err:
                    attempts.append(dict(source=entry['source'],reason=str(err)[:230]))
            if attempts:
                report['attempts']=attempts
            if 'prepared' in report and report.get('research') and not req.get('query'):
                store.remember_search(g,report)
            if 'prepared' not in report:
                report['draft_error']=('资料已保留，独立试算受阻。'+attempts[0]['reason'] if attempts else
                     '没有足够的可代入参数，未生成型号模型。可选择类别默认台架，或补资料、填参数、换件。')
        return report
    if action=='batch':
        ctx=store.context(g)
        limit=int(req.get('limit',32))
        if not 1<=limit<=200:
            raise ValueError('每批最多 200 个独立型号')
        offset=int(req.get('offset',0))
        if offset<0:
            raise ValueError('批次起点无效')
        rows=[]
        for ids in ctx['groups'][offset:offset+limit]:
            p=target(original,ids[0])
            report=store.lookup(p,online=False)
            rows.append(dict(ids=ids,status=report['status'],entries=len(report['entries']),
                             available=any(x.get('params') or x.get('vendor') for x in report['entries'])))
        return dict(items=rows,total=len(ctx['groups']))
    if action=='pins':
        proof=None
        if req.get('evidence'):
            from .inventory import identity
            ev=store.get('evidence',req['evidence'])
            if ev['identity']!=identity(target(original,req['part'])) or ev['entry']['kind']!=req['kind']:
                raise ValueError('脚序依据与所选元件或模型不匹配。')
            proof=ev['entry'].get('pin_proof')
        return pin_plan(original,req['part'],req['kind'],req.get('mapping'),replacement=req.get('replacement'),proof=proof)
    if action=='upload':
        return store.upload(target(original,req['part']),req['kind'],req,ai=req.get('ai') is True)
    if action=='preview':
        return store.preview(g,req)
    if action in WRITES:
        req={k:v for k,v in req.items() if k!='configured'}
        if req.get('expected')!=source_revision(g):
            raise ValueError('工程发生变化，请刷新盘点后重新审核。')
        if action=='decide':
            new=store.decide(g,req)
        else:
            new=store.undo(g,req['version'])
        return dict(graph=new,context=store.context(new))
    if action=='report':
        ctx=store.context(g)
        versions={v:store.inspect(g,v) for v in set(ctx['bindings'].values())}
        return dict(context=ctx,approved=versions,scope='仅记录工作台绑定及单项试算，不证明整机通过。')
    if action in ('audit','experiments','run','result','calibrate','diagnosis','statistics','compare'):
        from .experiments import operate as experiment
        return experiment(action,g,req,store)
    raise ValueError('未登记的设计验证操作')


def main():
    try:
        pack=json.loads(sys.stdin.buffer.read())
        from contextlib import redirect_stdout
        # Native PDF parsers can emit diagnostics. Keep worker stdout strictly JSON.
        with redirect_stdout(sys.stderr):
            data=operate(pack['action'],pack.get('graph'),pack['request'])
        out=json.dumps(data,ensure_ascii=False,allow_nan=False).encode()
    except Exception as e:
        out=json.dumps(dict(error=str(e)[:900] or type(e).__name__),ensure_ascii=False).encode()
    sys.stdout.buffer.write(out)


if __name__=='__main__':
    main()
