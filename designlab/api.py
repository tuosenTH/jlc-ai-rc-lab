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
    if action in ('find','prepare'):
        part=target(original,req['part'])
        args=dict(query=req.get('query',''),online=req.get('online') is True,refresh=req.get('refresh') is True)
        try:
            report=store.lookup(part,**args,ai=req.get('ai') is True)
        except (ValueError,OSError,RuntimeError) as e:
            if req.get('ai') is not True:
                raise
            fallback=store.lookup(part,**args,ai=False)
            fallback['warnings'].append('AI 选择未完成，保留规则提取的来源。'+str(e)[:140])
            report=fallback
        if action=='prepare':
            options=[x for x in report['entries'] if x.get('vendor') or x.get('params')]
            if options:
                entry=options[0]
                try:
                    args=dict(part=part['id'],kind=entry['kind'],evidence=entry['id'])
                    candidate=store.preview(g,args)
                    report['prepared']=dict(version=candidate['version'],status=candidate['status'],
                        evidence=entry['id'],kind=entry['kind'],blocked=candidate['draft']['blocked'],
                        part=part['id'],refs=candidate['draft']['refs'])
                except (ValueError,KeyError,RuntimeError,ArithmeticError) as err:
                    report['draft_error']='资料已保留，独立试算受阻。'+str(err)[:230]
            else:
                report['draft_error']='没有足够的可代入参数，未生成型号模型。可选择类别默认台架，或补资料、填参数、换件。'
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
        return pin_plan(original,req['part'],req['kind'],req.get('mapping'),replacement=req.get('replacement'))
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
        data=operate(pack['action'],pack.get('graph'),pack['request'])
        out=json.dumps(data,ensure_ascii=False,allow_nan=False).encode()
    except Exception as e:
        out=json.dumps(dict(error=str(e)[:900] or type(e).__name__),ensure_ascii=False).encode()
    sys.stdout.buffer.write(out)


if __name__=='__main__':
    main()
