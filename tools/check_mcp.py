"""Repeatable MCP regression for user-supplied or public project folders."""
import argparse
from hashlib import sha256
import html
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]


class Client:
    def __init__(self,folder,out,api=False):
        cmd=[sys.executable,'-B',str(ROOT/'rc_mcp.py'),'--root',str(folder),'--output',str(out)]
        if api:cmd.append('--allow-api')
        self.proc=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,cwd=ROOT)
        self.sequence=0
        self.log=[]
        self.request('initialize',dict(protocolVersion='2025-06-18',capabilities={},clientInfo=dict(name='rc-lab-check',version='1')))
        self.proc.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        self.proc.stdin.flush()
        self.tools=self.request('tools/list',{})['tools']

    def request(self,method,params):
        self.sequence+=1
        self.proc.stdin.write((json.dumps(dict(jsonrpc='2.0',id=self.sequence,method=method,params=params))+'\n').encode())
        self.proc.stdin.flush()
        line=self.proc.stdout.readline()
        if not line:raise RuntimeError('MCP 进程意外结束')
        result=json.loads(line)
        if result.get('id')!=self.sequence or 'result' not in result:raise RuntimeError('MCP 响应无效')
        return result['result']

    def call(self,name,**args):
        result=self.request('tools/call',dict(name='rc_'+name,arguments=args))
        text=result['content'][0]['text']
        self.log.append(dict(tool=name,arguments=args,ok=not result.get('isError'),response_sha256=sha256(text.encode()).hexdigest()))
        if result.get('isError'):raise RuntimeError(text)
        return json.loads(text)

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=10)
        self.proc.stdout.close()


def run_group(client,name,p):
    row=dict(file=name,info=p,sections=[],experiments=[],errors=[])
    project=p['project']
    modules=list(p['modules'])
    for i in range(20,p['module_count'],20):
        modules.extend(client.call('inspect',project=project,offset=i)['modules'])
    if modules:
        row['terminals']=client.call('parts',project=project,net=modules[0]['output'])
    diagnostic=client.call('diagnose',project=project,provider='rules',question='检查当前电路的工作状态')
    row['full']=diagnostic
    for module in modules:
        try:
            r=client.call('section',project=project,module=module['id'],voltage=1)
            if r['status']!='isolated_verified':raise ValueError('未验证')
            sample=client.call('waveform',run_id=r['run_id'],offset=r['samples']-1,limit=1)
            if sample['rows'][0][1]!=r['metrics']['last_sample_V']:raise ValueError('波形末值不一致')
            row['sections'].append(r)
        except (ValueError,RuntimeError) as exc:
            row['errors'].append(str(exc))
    chips=list(p.get('chips',[]))
    for i in range(20,p.get('chip_count',0),20):
        chips.extend(client.call('inspect',project=project,offset=i)['chips'])
    for m in chips:
        mode='joint' if m['mode']=='gpio' else 'integrated'
        try:
            result=client.call('experiment',project=project,module=m['id'],mode=mode)
            if result['source_sha256']!=p['source_sha256']:raise ValueError('工程指纹不匹配')
            if mode=='joint' and not result['metrics'].get('conversions'):raise ValueError('缺少 ADC 回读')
            row['experiments'].append(dict(module=m,report=result))
        except (ValueError,RuntimeError) as exc:
            row['errors'].append(m['id']+' '+str(exc))
    print(name[:24],p['group'],p['parts'],p['issues'],diagnostic['status'],len(row['sections']),'IC/MCU',len(row['experiments']),row['errors'],flush=True)
    return row


def publish(out,summary):
    (out/'regression.json').write_text(json.dumps(summary,ensure_ascii=False,indent=1),'utf8')
    doc=['<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>RC Lab 工程复验</title>',
         '<style>body{font:15px/1.7 system-ui;color:#173656;background:#f2f6fc;max-width:1050px;margin:auto;padding:4vw}section{background:white;border:1px solid #d8e3ee;border-radius:14px;padding:20px;margin:18px 0}h2{margin:0;font-size:18px}b{color:#99530b}a{color:#1357ba}article{border-top:1px solid #dce5ed;padding:14px 0}svg{max-width:580px;width:100%;display:block}small{color:#435978}summary{cursor:pointer}*{overflow-wrap:anywhere}</style>',
         '<h1>RC Lab · 工程回归</h1><p>共 '+str(len(summary['files']))+' 个工程文件。无源支路统一使用 1 V 理想输入、输出端外接引脚开路。电阻分压做直流扫描，RC 做零初始电压的阶跃响应，并逐点对比解析解。芯片台架和固件试验单列，均不计入整图成功。内置固件和额外负载用于边界试算。</p>']
    esc=lambda s:html.escape(str(s))
    for g in summary['groups']:
        doc.append('<section><h2>'+esc(g['file'])+'</h2>')
        if 'error' in g:
            doc.append('<b>'+esc(g['error'])+'</b></section>')
            continue
        p=g['info']
        name=p.get('group') or '工程原理图'
        state={'blocked':'阻断','completed':'已完成指定检查','needs_input':'需补条件','partial':'部分完成'}.get(g['full']['status'],g['full']['status'])
        doc.append(f"<p>{esc(name)} · {p['parts']} 个实例 · <b>整图检查{esc(state)}</b> · {p['issues']} 项预检问题 · 无源验证 {len(g['sections'])}/{p['module_count']} · 芯片及固件试算 {len(g['experiments'])}/{p.get('chip_count',0)}</p>")
        doc.append('<details><summary>预检与接线提示</summary>'+esc(p['kinds'])+'<br>'+'<br>'.join(map(esc,p['first_issues']+[e['message'] for e in p['wiring_errors']]+p['warnings']+g['errors']))+'</details>')
        if p.get('unmatched_chips'):doc.append('<p>需核对的其余通道　'+esc('、'.join(p['unmatched_chips']))+'</p>')
        for experiment in g.get('experiments',[]):
            m=experiment['module']
            result=experiment['report']
            c=json.loads(Path(result['report']).read_text('utf8'))['checks'][0]
            status='需核对' if c['status']=='attention' else '局部测量'
            doc.append(f'<article><strong>{esc(c["title"])} · {status}</strong><p>{esc(c["diagnosis"])}</p>')
            doc.append('<small>'+esc(' '.join(c['scope']))+'</small>')
            wave=c['cases'][0].get('waveform')
            if wave:
                pts=wave['rows']
                xhi=pts[-1][0]
                lo=min(r[1] for r in pts);hi=max(r[1] for r in pts)
                series=[(1,'#1765c5')]
                if c['kind']=='joint':
                    series.append((-1,'#008272'))
                    doc.append('<p>蓝色为 GPIO，绿色为 ADC 输入。</p>')
                    lo,hi=0,3.3
                doc.append('<svg viewBox="0 0 620 165"><path d="M68 14 V136 H560" fill="none" stroke="#8596a4"/>')
                for col,color in series:
                    pts_str=' '.join(f'{68+492*r[0]/xhi:.2f},{136-112*(r[col]-lo)/max(hi-lo,1e-12):.2f}' for r in pts)
                    doc.append(f'<polyline fill="none" stroke="{color}" stroke-width="2" points="{pts_str}"/>')
                doc.append(f'<g font-size="12" fill="#33516f"><text x="3" y="23">{hi:.4g} V</text><text x="3" y="136">{lo:.4g} V</text><text x="560" y="154" text-anchor="end">{xhi:.4g} s</text></g></svg>')
            doc.append(f'<p><a href="{esc(Path(result["report"]).name)}">查看工况、读数与网表</a></p></article>')
        for r in g['sections']:
            case=json.loads(Path(r['report']).read_text('utf8'))
            mod=case['module']
            w=case['waveform']
            pts=w['rows']
            xmax=pts[-1][0];ymax=case['metrics']['expected_steady_V']
            xy=' '.join(f'{50+490*x/xmax:.2f},{136-114*y/ymax:.2f}' for x,y in pts)
            doc.append('<article><strong>'+esc(mod['id']+' · '+'、'.join(mod['refs']))+'</strong>　'+esc(mod['input']+' → '+mod['output']+' / '+mod['ground']))
            doc.append('<div>假定开路的输出端引脚　'+esc('、'.join(mod['open_pins']) or '无')+'</div>')
            doc.append(f'<svg viewBox="0 0 600 172"><path d="M50 15 V136 H540" fill="none" stroke="#8596a4"/><polyline fill="none" stroke="#1765c5" stroke-width="2" points="{xy}"/><g fill="#305476" font-size="12"><text x="4" y="16">{ymax:.3g} V</text><text x="48" y="154">0</text><text x="545" text-anchor="end" y="154">{xmax:.4g} {esc(w["columns"][0])}</text></g></svg>')
            doc.append(f'<small>波形末值 {pts[-1][1]:.6g} V　最大绝对误差 {r["metrics"]["max_error_V"]:.3g} V　<a href="{esc(Path(r["report"]).name)}">网表和采样记录</a></small></article>')
        doc.append('</section>')
    (out/'index.html').write_text(''.join(doc)+'</html>','utf8')


def baseline(summary):
    return [dict(sha256=g['info']['source_sha256'],group=g['info']['group'],
                 required=[m['module']['refs'] for m in g['sections']],
                 experiments=sorted([e['module']['ref'],e['module']['mode'],e['module'].get('pin',-1)] for e in g.get('experiments',[])),
                 solved=g['full']['status']=='completed',issues=g['info']['issues'])
            for g in summary['groups'] if g.get('info')]


def check_baseline(summary,expected):
    # Local baselines measure outcomes. They never supply circuit values or solver choices.
    failures=[]
    actual=baseline(summary)
    for row in expected:
        cur=next((r for r in actual if (r['sha256'],r['group'])==(row['sha256'],row['group'])),None)
        if (not cur or cur['issues']>row['issues'] or row['solved'] and not cur['solved'] or
            any(refs not in cur['required'] for refs in row['required']) or
            any(m not in cur['experiments'] for m in row.get('experiments',[]))):
            failures.append([row['sha256'][:12],row['group']])
    return failures


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('folder',type=Path)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--baseline',type=Path,help='Local minimum successful coverage by source content and group')
    parser.add_argument('--schematics-only',action='store_true',help='Do not mix separate PCB imports into the schematic batch')
    parser.add_argument('--api-demo',action='store_true',help='API is called only for the built-in demo')
    args=parser.parse_args()
    out=args.out.resolve();out.mkdir(parents=True,exist_ok=True)
    c=Client(args.folder.resolve(),out,args.api_demo)
    try:
        data=c.call('catalog')
        if args.schematics_only:
            data['files']=[f for f in data['files'] if Path(f).suffix.lower() not in ('.epcb2','.kicad_pcb')]
        summary=dict(files=data['files'],groups=[],tools=[t['name'] for t in c.tools],transactions=c.log)
        for key in data['files']:
            try:
                info=c.call('open',file=key)
                if info.get('status')=='select_group':
                    for item in info['groups']:
                        try:
                            p=c.call('open',file=key,group=item['name'])
                            summary['groups'].append(run_group(c,key,p))
                        except RuntimeError as exc:summary['groups'].append(dict(file=key,error=str(exc),group=item['name']))
                else:summary['groups'].append(run_group(c,key,info))
            except RuntimeError as exc:summary['groups'].append(dict(file=key,error=str(exc)))
        p=c.call('open',file='demo:filter')
        sweep=c.call('sweep',project=p['project'],analysis='ac',input='IN',output='OUT',ground='GND',start=10,stop=100000)
        if abs(sweep['metrics']['cutoff_Hz']-1591.55)>1:raise RuntimeError('RC 截止频率不正确')
        summary['ac_demo']=sweep
        changed=c.call('sweep',project=p['project'],analysis='ac',input='IN',output='OUT',ground='GND',start=10,stop=100000,values={'C1':'200nF'})
        if abs(changed['metrics']['cutoff_Hz']-795.775)>1:raise RuntimeError('临时改值复验失败')
        summary['ac_changed']=changed
        if args.api_demo:
            r=c.call('diagnose',project=p['project'],provider='api',question='检查 RC 低通，目标截止频率 900 到 1100 Hz')
            summary['api_demo']=r
            if not r['provider']['called'] or not r['provider'].get('api') or not r.get('review',{}).get('api'):
                raise RuntimeError('真实 API 调用未完成')
        if args.baseline:
            expected=json.loads(args.baseline.read_text('utf8'))
            failures=check_baseline(summary,expected)
            summary['baseline_errors']=failures
        publish(out,summary)
        if summary.get('baseline_errors'):raise SystemExit('回归退化：'+str(summary['baseline_errors']))
        if not data['files'] or any(g.get('error') or g.get('errors') for g in summary['groups']):
            raise SystemExit('导入或局部验证失败，详见 regression.json')
    finally:c.close()


if __name__=='__main__':main()
