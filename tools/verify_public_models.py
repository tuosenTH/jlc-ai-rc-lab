"""Verify the published model data without downloading or changing anything."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import math
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sheet_models import FAMILIES, design, evaluate, quantity
from solver import solve_deck
from public_model_archive import replay as replay_catalog, validated_deck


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


def check_independent_rlc(lines,row):
    family=row['family']
    value=quantity(row['source_value'],{'R':'Ω','C':'F','L':'H'}[family])
    resistance=float(row['reference_ohms'])
    axis='v-sweep' if family=='R' else 'frequency'
    vectors,_=solve_deck(validated_deck(lines),[axis,'out'])
    require(len(vectors[axis])==len(vectors['out'])==int(row['points']), 'RLC data row count mismatch')
    for x,actual in zip(vectors[axis],vectors['out']):
        if family=='R':
            expected=x.real*value/(resistance+value)
        else:
            jw=2j*math.pi*x.real
            z=1/(jw*value) if family=='C' else jw*value
            expected=z/(resistance+z)
        require(abs(actual-expected)<=float(row['absolute_tolerance']),
                f'RLC response mismatch at {x.real:g}: {actual} vs {expected}')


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
    measurement={row['sku']:row for row in csv_rows(root/'independent-RLC-1593.csv')}
    require(set(measurement)=={path.stem for path in independent}, 'RLC evidence inventory mismatch')
    standard=sorted((root/'testbenches').glob('*.cir'))
    for path in standard+independent:
        lines=path.read_text('utf-8-sig').splitlines()
        try:
            if replay and path.parent.name=='independent-testbenches':
                check_independent_rlc(lines,measurement[path.stem])
            elif replay:
                replay_catalog(lines)
            else:
                validated_deck(lines)
        except (ValueError,RuntimeError) as exc:
            raise ValueError(f'{path.parent.name}/{path.name}: {exc}') from exc
    return len(standard),len(independent)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--full', action='store_true',
                   help='also ask ngspice to complete every archived catalog deck')
    args = p.parse_args()
    print(f'{check_lab()} lab decks passed numeric model assertions')
    standard,independent=audit(args.full)
    if args.full:
        print(f'{standard} catalog decks completed ngspice; {independent} independent RLC decks passed analytic comparisons')
    else:
        print(f'{standard+independent} catalog decks passed syntax and inventory checks')
    vendor = ROOT / 'model-library' / 'vendor-index'
    for name, expected in [('packages.csv', 209), ('members.csv', 4624),
                           ('official-channels.csv', 59), ('pending-or-unavailable.csv', 1008)]:
        require(len(csv_rows(vendor / name)) == expected, f'{name}: vendor index count mismatch')
    print('209 vendor package references / 4624 archived members indexed; no vendor payload required')


if __name__ == '__main__':
    main()
