"""Pass-through terminals and bounded, explicitly paired mechanical contacts."""
from collections import Counter
import re


def identify(part):
    if part['kind'] != 'UNSUPPORTED' or not part.get('unresolved'):
        return None
    meta = part.get('sourceMetadata') or {}
    name = str(meta.get('mpn') or part.get('value') or '').strip().upper()
    ref = part['ref'].upper()
    numbers = part['pin_numbers']
    count = len(numbers)
    if not count or not all(numbers) or len(set(numbers)) != count or len(part['nets'])!=count:
        return None
    if any(not p.get('number') or p['id'] != p['number'] for p in meta.get('pins', [])):
        return None
    if count == 1 and re.fullmatch(r'TP\d+', ref) and re.fullmatch(r'TEST[ _-]?POINT|TP', name):
        return 'probe'
    if re.fullmatch(r'(?:CN|J|P|H)\d+', ref) and count <= 64:
        description = str(meta.get('description',''))
        layout = re.match(r'(\d+)\s*[xX×]\s*(\d+)[Pp]\b', description)
        if (layout and int(layout[1])*int(layout[2]) == count and
                re.search(r'直插|排针|排母|header|连接器', description, re.I)):
            return 'connector'
        single = re.match(r'PIN:\s*(\d+)P\b', description, re.I)
        if single and int(single[1])==count and '直插' in description:
            return 'connector'
        header = re.fullmatch(r'(?:PIN[ _-]?)?HEADER[ _-]?(\d+)X(\d+)P?', name)
        if header and int(header[1])*int(header[2])==count:
            return 'connector'
    if not re.fullmatch(r'(?:SW|S|KEY)\d+',ref):
        return None
    if count == 2 and re.fullmatch(r'(?:SW[-_ ]?)?(?:SPST|PUSH|BUTTON)(?:[-_ ]?NO)?',name):
        return 'spst'
    if name == 'FATAR_KEYBED' and set(numbers) == {'1','2','3','4'}:
        return 'dual'
    return None


def resolve_contacts(graph):
    """Resolve only the model-related ERC findings on the matching instances."""
    handled = {}
    for part in graph['parts']:
        model = identify(part)
        if not model or len(part['unresolved'])!=1:
            continue
        handled[(part.get('pageId'),part.get('editorId'),tuple(part.get('instance',[])))] = model
        part['unresolved'] = []
        if model in ('probe','connector'):
            part.update(kind='TERMINAL',model_type='TERMINAL',
                        model_scope='无源测试点或连接器，各端子独立，不施加激励。')
        else:
            labels = '1–2、3–4 两组独立触点' if model=='dual' else '两脚独立开关'
            part.update(kind='CONTACT',contact=model,model_setting='0',model_type='CONTACT',
                        model_scope=labels+'，闭合 1 Ω、断开 1 TΩ，忽略回弹。')
    if not handled:
        return graph
    remaining = []
    for finding in graph['erc']:
        key = (finding.get('pageId'),finding.get('objectId'),tuple(finding.get('instance',[])))
        model = handled.get(key)
        if model and finding['code']=='unsupported-model':
            continue
        if model=='probe' and finding['code']=='unconnected-pin':
            finding=dict(finding,severity='warning',hint='孤立的无源测试点不参与求解，请核对 PCB 网络。')
        remaining.append(finding)
    graph['erc']=remaining
    graph['issues']=[item['message'] for item in remaining if item['severity']=='error']
    # Ignore only isolated terminal pins. A net shared by real devices remains part of the circuit.
    counts=Counter(net for part in graph['parts'] for net in part['nets'])
    unused={net for part in graph['parts'] if part['kind']=='TERMINAL'
            for net in part['nets'] if counts[net]==1 and re.fullmatch(r'N_auto_\d+_*',net)}
    graph['nets']=[net for net in graph['nets'] if net not in unused]
    graph['inactiveTerminalNets']=sorted(unused)
    return graph


def contact_deck(part, setting, mode, sequence=None):
    """Return a trusted subcircuit in physical pin order, including two timed poles."""
    dual = part['contact']=='dual'
    if setting not in (('0','1','first','second','pulse') if dual else ('0','1','pulse')):
        raise ValueError(part['ref']+' 的触点状态无效')
    if setting=='pulse' and mode!='tran':
        raise ValueError('定时触点需要选择瞬态分析')
    numbers=part['pin_numbers']
    # Map numbered contacts to the instance's actual connection order.
    ports=['P'+str(i+1) for i in range(len(numbers))]
    pairs=[ports] if not dual else [[ports[numbers.index(n)] for n in pair] for pair in ('12','34')]
    offsets=sequence or [(1,5),(2.5,4)]
    body=[]
    for i,(a,b) in enumerate(pairs):
        if setting=='pulse':
            start,end=offsets[i]
            body.extend([f'V{i} c{i} {b} PULSE(0 1 {start:g}m 1u 1u {end-start:g}m 10000)',
                         f'S{i} {a} {b} c{i} {b} contact'])
        else:
            closed=setting=='1' or setting==('first','second')[i]
            body.append(f'R{i} {a} {b} '+('1' if closed else '1e12'))
    if setting=='pulse':
        body.append('.model contact SW(Ron=1 Roff=1e12 Vt=0.5 Vh=0.05)')
    return ports,body
