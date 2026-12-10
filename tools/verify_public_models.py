"""Verify the published model data without downloading or changing anything."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sheet_models import FAMILIES, design, evaluate
from solver import solve_deck


def require(flag, message):
    if not flag:
        raise ValueError(message)


def csv_rows(path):
    with path.open(encoding='utf8', newline='') as stream:
        return list(csv.DictReader(stream))


def check_lab():
    lab = ROOT / 'datasheet_lab'
    rows = json.loads((lab / 'sources.json').read_text('utf8'))
    require(len(rows) == len({r['code'] for r in rows}) == 170, 'Lab inventory mismatch')
    require(Counter(design(r)['kind'] for r in rows) == dict.fromkeys(FAMILIES, 10),
            'Lab family inventory mismatch')
    for row in rows:
        sku = row['code']
        spec = design(row)
        folder = lab / 'parts' / sku
        for name, field in [('model.lib', 'lib'), ('test.cir', 'deck')]:
            require((folder / name).read_text('utf8').splitlines() == spec[field],
                    f'{sku}: {name} differs from generated model')
        require(evaluate(spec)['passed'], f'{sku}: SPICE numeric threshold failed')
    return len(rows)


def audit(replay):
    root = ROOT / 'model-library' / 'catalog-audit'
    rows = csv_rows(root / 'status-9054.csv')
    ready = {p['sku'] for p in rows if p['status'] == 'model_ready'}
    require(len(rows) == len({p['sku'] for p in rows}) == 9054, 'Audit SKU inventory mismatch')
    require(len(ready) == 2792, 'Audit model inventory mismatch')
    for folder, suffix in [('models', '.lib'), ('testbenches', '.cir')]:
        require({p.stem for p in (root / folder).glob('*' + suffix)} == ready,
                f'Audit {folder} inventory mismatch')
    independent = sorted((root / 'independent-testbenches').glob('*.cir'))
    require(len({p.stem for p in independent}) == 1593 and
            {p.stem for p in independent} <= ready, 'Audit independent bench inventory mismatch')
    decks = sorted((root / 'testbenches').glob('*.cir')) + independent
    permitted = re.compile(r'\s*\.(?:subckt|ends|model|end|op|ac|dc|tran|temp)\b', re.I)
    for path in decks:
        lines = path.read_text('utf-8-sig').splitlines()
        require(bool(lines) and lines[-1].strip().lower() == '.end', f'{path}: missing .end')
        body = [line for line in lines[1:] if line.strip() and not line.lstrip().startswith('*')]
        require(all(not line.lstrip().startswith('.') or permitted.match(line) for line in body),
                f'{path}: unexpected SPICE directive')
        if replay:
            try:
                _, log = solve_deck(['Public catalog qualification'] + body, [])
                require(any(re.search(r'No\. of Data Rows\s*:\s*[1-9]\d*', x, re.I) for x in log),
                        'ngspice returned no data rows')
            except (ValueError, RuntimeError) as exc:
                raise ValueError(f'{path.parent.name}/{path.name}: {exc}') from exc
    return len(decks)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--full', action='store_true',
                   help='also ask ngspice to complete every archived catalog deck')
    args = p.parse_args()
    print(f'{check_lab()} lab decks passed numeric model assertions')
    count = audit(args.full)
    print(f'{count} catalog decks passed ' + ('ngspice completion and inventory checks'
                                               if args.full else 'syntax allowlist and inventory checks'))
    vendor = ROOT / 'model-library' / 'vendor-index'
    for name, expected in [('packages.csv', 209), ('members.csv', 4624),
                           ('official-channels.csv', 59), ('pending-or-unavailable.csv', 1008)]:
        require(len(csv_rows(vendor / name)) == expected, f'{name}: vendor index count mismatch')
    print('209 vendor package references / 4624 archived members indexed; no vendor payload required')


if __name__ == '__main__':
    main()
