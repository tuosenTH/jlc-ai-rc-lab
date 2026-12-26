"""Local snapshots of parsed circuits and DC inputs. Never accept a graph or path over HTTP."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3

from .dc_drawing import layout
from .inventory import digest
from .static_matrix import analyze, validated
from .static_plan import plan
from .static_review import Review
from .static_select import common_value, config, has_constraints, selection_key

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FILE = Path(os.environ.get('RC_LAB_STUDY_DIR') or ROOT/'work'/'static-studies')/'studies.sqlite'
FORMAT = 'rc-lab-local-study-v1'
PREFIX = 'study:'
ACTIONS = {'study_save', 'study_list', 'study_open', 'study_peek', 'study_archive'}
LOCAL = {'board_scan', 'board_run', 'pin_parts', 'pin_bind', 'static_plan', 'static_run', 'static_loads', 'static_coverage', 'static_record', 'static_extract', 'static_supply', 'static_meter', 'static_regulation', 'static_compare', 'static_review',
         'static_trial', 'static_profiles', 'static_select', 'static_matrix', 'study_save'}
MAX_BYTES = 32 << 20
PAGE = 50
GRAPH_FIELDS = frozenset(('sheet','nets','parts','wires','issues','erc','wire_named_anchors',
    'wire_power_anchors','board_evidence','source_sha256','simulation_sha256','quarantine',
    'editorPageNames','editorDrawing','review_bindings','static_demo','protection_demo','teaching_fixture','regulation_demo','network_demo'))


def text(value, maximum, *, required=False):
    if (not isinstance(value, str) or len(value) > maximum or any(ord(c) < 32 for c in value)
            or (required and not value.strip())):
        raise ValueError(f'项目名称或说明格式不正确，最多 {maximum} 字。')
    return value.strip()


def key(value):
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value):
        raise ValueError('复算项目标识无效，请回到本机项目页选择。')
    return value


def encode(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':'))


def same_input(a, b):
    """JSON in the browser collapses 5.0 to 5. Never equate booleans, strings or changed numbers."""
    if type(a) in (int, float) and type(b) in (int, float):
        return a == b
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same_input(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(same_input(x, y) for x, y in zip(a, b))
    return a == b


class StudyEvidence:
    """A read-only set of electrical facts already selected for a saved scenario."""
    def __init__(self, graph):
        self.facts = graph.get('_study_currents', {})

    def get(self, kind, key):
        row = self.facts.get(key)
        if kind != 'static_current' or not row or digest([kind, row]) != key:
            raise ValueError('副本中没有这条耗流依据，请改用手填值或从原工程重新保存。')
        return row


def normalized(g, req, store=None):
    if (not isinstance(req, dict) or req.keys()-{'revision','cases','targets','trial','selection','search'}
            or sum(req.get(k) is not None for k in ('trial','selection','search')) > 1):
        raise ValueError('一次仅保存一份工况清单及一个选值或试算设置。')
    d, cases, targets, packet, batch = validated(g, req)
    mode, ref, focus = 'matrix', '', None
    choice = req.get('selection')
    trial = req.get('trial')
    search = req.get('search')
    if choice is not None:
        if not isinstance(choice, dict) or set(choice) != {'key','search','ohm','corner'}:
            raise ValueError('请重新选择标准电阻与偏差点。')
        cfg, row, values, offsets = config(g, d, cases, choice['search'])
        if (choice['key'] != selection_key(batch, cfg) or type(choice['ohm']) not in (int,float)
                or choice['ohm'] not in values or not isinstance(choice['corner'], str)
                or choice['corner'] not in offsets):
            raise ValueError('选值与工况不匹配，请先重新筛选。')
        packet['selection'] = dict(choice, search=cfg)
        mode, ref, focus = 'comparison', row['ref'], row['id']
    elif trial is not None:
        if (not isinstance(trial, dict) or set(trial) != {'batch','name','finding'} or trial['batch'] != batch
                or trial['name'] not in [c['name'] for c in cases] or not isinstance(trial['finding'], str)
                or not re.fullmatch('[0-9a-f]{24}',trial['finding'])):
            raise ValueError('试算与原工况不匹配，请重新审查。')
        mode, packet['trial'] = 'comparison', trial
    elif search is not None:
        cfg, row, _, _ = config(g,d,cases,search)
        mode, ref, focus, packet['search'] = 'selection', row['ref'], row['id'], cfg
    # Reuse the solver's preflight, including checks for GPIO identity and purpose.
    # A physically blocked operating point is itself a valid record to investigate.
    if trial is not None:
        change = analyze(g, packet, store)['change']
        focus = change.get('part') or change.get('resistor')
        ref = next((p['ref'] for p in d['items'] if p['id']==focus), '')
    else:
        reviews = [Review(g, case['scenario'], store, template=d) for case in cases]
        if choice is not None or search is not None:
            common_value(reviews, row)
            if not targets and not any(has_constraints(r) for r in reviews):
                raise ValueError('请先设置读数要求、工作区预期、门限或电流限制。')
    refs = {p['id']:p['ref'] for p in d['items']}
    if focus is None:
        focus = next((t['spec']['id'] for t in targets if 'id' in t['spec']), None)
    if focus is None:
        pins = {pin['key']:pin['id'] for pin in d['gpio_pins']}
        focus = next((pins[k] for c in cases for k in c['scenario'].get('logic',{}) if k in pins), None)
    if focus is None:
        selected_nets = {t['spec']['net'] for t in targets if 'net' in t['spec']}
        focus = next((r['id'] for r in d['items'] if r['kind']=='D_ARRAY'
                      and any(x['mid'] in selected_nets for x in r['array']['paths'])), None)
        if focus is None:
            focus = next((r['id'] for r in d['items'] if r['kind']=='R' and selected_nets.intersection(r['nets'])), None)
    return packet, dict(revision=d['revision'], mode=mode, parts=len(d['items']), count=len(cases), ref=ref,
                        focus=focus, focus_ref=refs.get(focus,''), target_count=len(targets))


def snapshot(g, name, description, req, store=None):
    if not isinstance(g,dict) or not g.get('parts') or g.get('pcb'):
        raise ValueError('请先打开原理图。')
    name, description = text(name,72,required=True), text(description,520)
    if store is None and '_study_currents' in g:
        store = StudyEvidence(g)
    g = {k: v for k, v in g.items() if k in GRAPH_FIELDS}
    packet, info = normalized(g,req,store)
    facts = {}
    for case in packet['cases']:
        for edit in case['scenario'].get('edits',{}).values():
            code = edit.get('current_key','')
            if code.startswith('web-') and code[4:] not in facts:
                if store is None:
                    from .review import Store
                    store = Store()
                facts[code[4:]] = store.get('static_current',code[4:])
    if facts:
        g['_study_currents'] = facts
    demo = bool(g.get('static_demo') or g.get('protection_demo') or g.get('teaching_fixture'))
    info.update(title=name, description=description, source=g.get('source_sha256'), demo=demo,
                sheet=g.get('sheet') if isinstance(g.get('sheet'),str) else '')
    payload = encode(dict(format=FORMAT,meta=info,request=packet,graph=g))
    raw = payload.encode('utf8')
    if len(raw)>MAX_BYTES:
        raise ValueError('单个复算项目超过 32 MiB，请减少工况或缩小图纸范围。')
    return sha256(raw).hexdigest(), info, raw


def terms(graph):
    refs = {str(p['ref']) for p in graph['parts']}
    nets = {re.sub(r'^s_[0-9a-f]{24,}:', '', n, flags=re.I) for n in graph['nets'] if isinstance(n,str)}
    return dict(refs=sorted(refs), nets=sorted(nets))


def catalog_entry(item):
    if not (isinstance(item,dict) and item.get('mode') in ('matrix','comparison','selection')
            and all(isinstance(item.get(k),str) for k in ('title','description','sheet','revision','focus_ref','ref'))
            and all(type(item.get(k)) is int and item[k]>=0 for k in ('parts','count','target_count'))):
        raise ValueError('本机条目信息损坏。')
    key(item['revision'])
    text(item['title'],72,required=True)
    text(item['description'],520)
    return item


class Shelf:
    def __init__(self, path=DEFAULT_FILE):
        self.path = Path(path)

    def connect(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        db = sqlite3.connect(self.path,timeout=8)
        db.execute('CREATE TABLE IF NOT EXISTS studies (id TEXT PRIMARY KEY, created TEXT NOT NULL, '
                   'meta TEXT NOT NULL, body BLOB NOT NULL, archived INTEGER NOT NULL DEFAULT 0)')
        return db

    def save(self, graph, title, description, request, store=None):
        uid, summary, body = snapshot(graph,title,description,request,store)
        now = datetime.now(timezone.utc).isoformat(timespec='milliseconds')
        with closing(self.connect()) as db, db:
            cursor = db.execute('INSERT OR IGNORE INTO studies(id,created,meta,body) VALUES (?,?,?,?)',
                                (uid,now,encode(dict(summary,terms=terms(graph))),body))
            created = cursor.rowcount==1
            row = db.execute('SELECT created,body,archived FROM studies WHERE id=?',(uid,)).fetchone()
            if row[1]!=body:
                raise ValueError('本机已有同标识的损坏副本，未覆盖。')
        return dict(summary,id=uid,created=row[0],new=created,archived=bool(row[2]))

    def catalog(self, offset=0):
        if type(offset) is not int or not 0<=offset<=1000000:
            raise ValueError('项目列表页码无效。')
        if not self.path.is_file():
            return dict(items=[],total=0,offset=offset,skipped=0,index={})
        with closing(self.connect()) as db:
            total = db.execute('SELECT COUNT(*) FROM studies').fetchone()[0]
            rows = db.execute('SELECT id,created,meta,archived FROM studies ORDER BY created DESC,id LIMIT ? OFFSET ?',
                              (PAGE,offset)).fetchall()
        items, index = [], {}
        for uid, stamp, raw, archived in rows:
            try:
                item = catalog_entry(json.loads(raw))
                revision = item['revision']
                names = item.pop('terms',None)
                if revision not in index:
                    if names is None:
                        # Older records contain only a summary. Load each distinct drawing once.
                        names = terms(self.load(uid)[0])
                    if not isinstance(names,dict) or any(not isinstance(names.get(k),list)
                            or not all(isinstance(v,str) for v in names[k]) for k in ('refs','nets')):
                        raise ValueError('检索信息损坏。')
                    index[revision] = names
                items.append(dict(item,id=key(uid),created=stamp,archived=bool(archived)))
            except (TypeError,ValueError,KeyError,AttributeError):
                continue
        return dict(items=items,total=total,offset=offset,skipped=len(rows)-len(items),index=index)

    def load(self, uid):
        uid = key(uid)
        if not self.path.is_file():
            raise ValueError('该复算项目不在本机项目库中。')
        with closing(self.connect()) as db:
            row = db.execute('SELECT created,body,archived FROM studies WHERE id=?',(uid,)).fetchone()
        if not row:
            raise ValueError('该复算项目不在本机项目库中。')
        stamp, body, archived = row
        if not isinstance(body,bytes) or len(body)>MAX_BYTES or sha256(body).hexdigest()!=uid:
            raise ValueError('保存的副本内容校验失败，已停止复算。')
        data = json.loads(body)
        if data.get('format')!=FORMAT:
            raise ValueError('不支持的复算副本版本。')
        meta = catalog_entry(data['meta'])
        g = data['graph']
        if plan(g)['revision']!=meta['revision'] or data['request']['revision']!=meta['revision']:
            raise ValueError('当前解析或静态模型与保存版本不匹配，请重新导入图纸并复核工况。')
        return g,dict(meta,id=uid,created=stamp,archived=bool(archived),request=data['request'])

    def archive(self, uid, archived):
        if type(archived) is not bool:
            raise ValueError('请明确指定归档或恢复。')
        key(uid)
        if not self.path.is_file():
            raise ValueError('找不到复算项目。')
        with closing(self.connect()) as db, db:
            if not db.execute('UPDATE studies SET archived=? WHERE id=?',(int(archived),uid)).rowcount:
                raise ValueError('找不到复算项目。')
        return dict(id=uid,archived=archived)

    def project(self, project, action, req):
        if not isinstance(project,str) or not project.startswith(PREFIX):
            raise ValueError('请选择有效的本机复算项目。')
        if action not in LOCAL or any(req.get(k) for k in ('ai','online','configured','public_search')):
            raise ValueError('复算副本仅允许本机静态分析。请从主工作台导入原图进行联网或模型审核。')
        g, info = self.load(project[len(PREFIX):])
        # Reuse the exact saved representation when unpacking equivalent browser input.
        # A fresh edit remains subject to the normal batch and finding checks.
        packet = req.get('request') if action == 'study_save' else req.get('matrix') if action in ('static_meter','static_regulation') else req
        if isinstance(packet,dict) and action in ('study_save','static_matrix','static_select','static_meter','static_regulation'):
            for field, original in info['request'].items():
                if field in packet and same_input(packet[field],original):
                    packet[field] = original
        return g

    def action(self, name, req, graph=None, *, confirmed=False, store=None):
        fields = {'study_save':{'title','description','request'}, 'study_archive':{'id','archived'},
                  'study_list':{'offset'}, 'study_open':{'id'}, 'study_peek':{'id'}}
        if name not in fields or not isinstance(req,dict) or req.keys()-fields[name]-{'project'}:
            raise ValueError('未知的本机复算项目设置。')
        if name in ('study_save','study_archive') and not confirmed:
            raise ValueError('请在本机项目页面确认保存或归档。')
        if name=='study_list':
            return self.catalog(req.get('offset',0))
        if name=='study_archive':
            return self.archive(req.get('id'),req.get('archived'))
        if name=='study_save':
            return self.save(graph,req.get('title'),req.get('description',''),req.get('request'),store)
        g, info = self.load(req.get('id'))
        if name=='study_open':
            return dict(project=PREFIX+info['id'],study=info)
        from .static_matrix import checked_targets
        packet = info.pop('request')
        pane = layout(g)
        pane.pop('bindings',None)
        data = plan(g)
        owners = {s.get('owner') for c in packet['cases'] for s in c['scenario']['sources']}
        ldo_rows = [r for r in data['ldos'] if r['sheet'] and r['id'] in owners]
        # Prefer a rail the user is checking, then a part that needs no CE bias.
        # This is a preview hint only. Do not change stored metadata or IDs.
        measured = {t['net'] for t in packet['targets'] if t['metric']=='node_V'}
        ldo_rows.sort(key=lambda r: (r['ports']['out'] not in measured, bool(r['ports'].get('enable'))))
        if (info['mode']=='matrix' and ldo_rows and ldo_rows[0]['ports']['out'] in measured
                and not any('id' in t for t in packet['targets'])):
            info.update(focus=ldo_rows[0]['id'], focus_ref=ldo_rows[0]['ref'])
        ldos = [r['ref'] for r in ldo_rows]
        return dict(study=info,layout=pane,ldos=ldos,targets=checked_targets(data,packet['targets']),
                    search=packet.get('search'),selection=packet.get('selection'),cases=[
                        dict(name=c['name'],notes=c['notes'],sources=[
                            {k:s[k] for k in ('net','volts','series_ohm','role','limit_mA') if k in s}
                            for s in c['scenario']['sources']]) for c in packet['cases']])
