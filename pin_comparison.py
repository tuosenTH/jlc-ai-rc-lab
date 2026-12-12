"""Compare declared PCB pad nets with schematic pins by reference and pad number."""
from collections import Counter, defaultdict
import re


def compare_pins(graph, board):
    pads = defaultdict(set)
    footprints = Counter(item['ref'] for item in board['footprints'] if item['ref'])
    for pad in board['pads']:
        if pad['ref'] and pad['number']:
            pads[pad['ref'], pad['number']].add(pad['net'])
    if not pads:
        raise ValueError('PCB 缺少带位号和编号的焊盘')

    rows = []
    seen = set()
    references = Counter(part['ref'] for part in graph['parts'])
    for part in graph['parts']:
        ref = part['ref']
        metadata = part.get('sourceMetadata') or {}
        originals = {pin['id']:pin for pin in metadata.get('pins', [])}
        for pin_id, net in zip(part['pin_numbers'], part['nets']):
            pin = originals.get(pin_id, {})
            number = pin.get('number', pin_id)
            key = ref, number
            seen.add(key)
            physical = pads.get(key, set())
            if not number or references[ref]>1 or footprints[ref]>1 or len(physical)>1:
                status = '引脚不唯一'
            elif not physical:
                status = 'PCB 缺少焊盘'
            elif pin.get('nc'):
                status = 'NC' if physical=={''} and re.fullmatch(r'N_auto_\d+_*', net) else 'NC 冲突'
            elif re.fullmatch(r'N_auto_\d+_*', net):
                status = '原理图待核对'
            elif physical=={net}:
                status = '一致'
            else:
                status = '网络名不同'
            rows.append(dict(ref=ref, pin=number, schematic=net, pcb=sorted(physical),
                             status=status, part=part['id']))

    for ref, number in sorted(pads.keys()-seen):
        rows.append(dict(ref=ref, pin=number, schematic='', pcb=sorted(pads[ref,number]),
                         status='原理图缺少引脚', part=None))
    counts = Counter(row['status'] for row in rows)
    return dict(rows=rows, matched=counts['一致'], nc=counts['NC'],
                review=len(rows)-counts['一致']-counts['NC'])
