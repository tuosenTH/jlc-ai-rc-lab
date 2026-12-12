"""Retain unowned geometry for inspection. Never synthesize conductivity from it."""


def isolate(graph,pages,compiler):
    from editor_topology import vec,on
    data=[];affected=set()
    by_page={p['id']:p.get('unverifiedLines',[]) for p in pages}
    comparisons=0
    for index,(path,pid) in enumerate(compiler.inst):
        unowned=by_page[pid]
        if not unowned:
            continue
        def same(row):
            return row.get('pageId')==pid and list(row.get('instance',[]))==list(path)
        terminals=[(vec(xy),net) for p in graph['parts'] if same(p) for xy,net in zip(p['pins'],p['nets'])]
        wires=[(vec(w['a']),vec(w['b']),w['net']) for w in graph['wires'] if same(w)]
        local=set();ambiguous=0
        for item in unowned:
            a,b=[vec(compiler.simxy(index,vec(item[k]))) for k in ('a','b')]
            comparisons+=len(terminals)+len(wires)
            if comparisons>5_000_000:
                raise ValueError('待核对线段关联范围过大，请缩小图纸组。')
            related={n for pt,n in terminals if on(pt,a,b)}
            related.update(n for u,v,n in wires if on(a,u,v) or on(b,u,v) or on(u,a,b) or on(v,a,b))
            if not related:
                ambiguous+=1
            local.update(related)
            data.append(dict(pageId=pid,instance=list(path),source=item['id'],parent=item['parent'],
                             a=compiler.simxy(index,vec(item['a'])),b=compiler.simxy(index,vec(item['b'])),nets=sorted(related)))
        affected.update(local)
        msg=f"{pid} 有 {len(unowned)} 个缺少 WIRE 归属的线段，关联 {len(local)} 个网络，{ambiguous} 个线段尚未定位。整图仿真暂停。"
        graph['issues'].append(msg)
        graph.setdefault('erc',[]).append(dict(severity='error',code='unverified-geometry',message=msg,pageId=pid,
                                                page=pid,instance=list(path),x=0,y=0,ref='',
                                                hint='请在原生编辑器核对导线与装配版本并重新导出。'))
    graph['quarantine']=dict(lines=data,nets=sorted(affected),policy='未连接、未自动补线，不将关联网络作为已确认的局部电路。')


def touches(module,nets):
    """Check all explicit net and pin fields recursively, including shared rails and feedback."""
    if not nets:
        return False
    if isinstance(module,dict):
        return any(touches(v,nets) for v in module.values())
    if isinstance(module,(list,tuple)):
        return any(touches(v,nets) for v in module)
    return isinstance(module,str) and module in nets
