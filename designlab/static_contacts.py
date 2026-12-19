"""Reference electrical endpoints to original schematic pins, never to assumed PCB positions."""
from collections import defaultdict
import re

from .dc_drawing import layout


def index(graph, change=None):
    """Only name original pins with explicit unambiguous numbering and connected nets."""
    terminals = defaultdict(list)
    pads = defaultdict(list)
    quarantine = set(graph.get('quarantine', {}).get('nets', []))
    moved = change.get('part') if change and change['kind'] in ('series', 'swap') else None
    for part in graph['parts']:
        # The generic importer may lack a solver primitive even for a fully wired footprint.
        model_gap = f"{part['ref']} 类型 {part['kind']} 尚未接入求解器"
        if (part['id'] == moved or part.get('pending_roles') or
                any(issue != model_gap for issue in part.get('unresolved', []))):
            continue
        nets = part.get('nets') or []
        numbers = [str(n).strip() if n is not None else '' for n in part.get('pin_numbers') or []]
        meta = (part.get('sourceMetadata') or {}).get('pins') or []
        if len(numbers) != len(nets) or (meta and len(meta) != len(nets)):
            continue
        ref = part['ref']
        is_pad = len(nets) == 1 and (part.get('kind') == 'TESTPOINT' or
                 re.fullmatch(r'(?:TP|TESTPOINT)[-_]?\d+[A-Z]?', ref, re.I) is not None)
        for i, net in enumerate(nets):
            num = numbers[i]
            if (not num or numbers.count(num) != 1 or not net or net in quarantine or
                    re.fullmatch(r'(?:NC|N/C|NO[ _-]?CONNECT)(?:[._-]\d*)?', net.strip(), re.I)):
                continue
            if meta and (not isinstance(meta[i], dict) or meta[i].get('nc') or
                         str(meta[i].get('number',num)).strip() != num):
                continue
            if is_pad:
                pads[net].append(ref)
            terminals[net].append(dict(id=part['id'], ref=ref, number=num, index=i, net=net, testpoint=is_pad,
                                       label=f'{ref}.{num}', page=part.get('pageId','')))
    return terminals, pads


def pair(terminals, probe, row, parts, preferred, case):
    """Prefer the actual measured component, then a labelled test point or a local pair."""
    a, b = row['a'], row['b']
    if probe['kind'] == 'rail':
        owner = next((s.get('owner') for s in case['scenario']['sources'] if s['net']==b), None)
        candidates = terminals.get(b, [])
        end = min(candidates, key=lambda c:(c['id'] != owner, not c['testpoint']), default=None)
        return None, end
    if probe['kind'] == 'resistor':
        def match(net):
            return next((c for c in terminals.get(net, []) if c['id']==probe['id']), None)
        return match(a), match(b)
    pos, neg = terminals.get(a, []), terminals.get(b, [])
    common = {c['id'] for c in pos}.intersection(c['id'] for c in neg)
    desired = next((pid for pid in preferred if pid in common), None)
    def rank(c):
        return (c['id']!=desired, not c['testpoint'], c['id'] not in common, len(parts[c['id']]['nets']))
    first = min(pos, key=rank, default=None)
    last = min(neg, key=lambda c:(c['id']!=desired, not c['testpoint'],
               first is None or c['id']!= first['id'], first is None or c['page']!=first['page'], rank(c)), default=None)
    return first, last


def drawing(graph, contacts, nets):
    """Never synthesize endpoints for drawings without pin coordinates."""
    sheet = layout(graph)
    sheet.pop('bindings', None)
    placed = {p['id'] for p in sheet['parts']}
    sheet['terminals'] = [c for n in sorted(nets) for c in contacts.get(n, []) if c['id'] in placed]
    return sheet
