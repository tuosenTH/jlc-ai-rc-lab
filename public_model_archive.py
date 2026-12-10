"""Read-only access to the published SKU catalog and its fixed SPICE testbenches."""
import csv
from functools import lru_cache
from pathlib import Path
import re
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent / 'model-library' / 'catalog-audit'
SKU = re.compile(r'C[1-9]\d{1,9}')
DIRECTIVE = re.compile(r'\.(?:subckt|ends|model|end|op|ac|dc|tran|temp)\b', re.I)
RUN_ROWS = re.compile(r'No\.\s*of Data Rows\s*:\s*(\d+)', re.I)


@lru_cache(maxsize=1)
def archive_index():
    index = ROOT / 'status-9054.csv'
    if not index.is_file():
        return {}
    with index.open(encoding='utf-8-sig', newline='') as stream:
        return {row['sku']: row for row in csv.DictReader(stream)
                if SKU.fullmatch(row['sku']) and row['status'] == 'model_ready'}


def https_url(value):
    if not value or any(ord(c) < 32 for c in value):
        return ''
    try:
        parsed = urlsplit(value)
        if parsed.scheme == 'https' and parsed.hostname and not parsed.username and not parsed.password:
            return value
    except ValueError:
        pass
    return ''


def product(row):
    return dict(code=row['sku'], mpn=row['model'], brand=row['brand'], category=row['category'],
                url=https_url(row['product_url']), pdf=https_url(row['datasheet']),
                sha256=row['detail_sha256'])


def validated_deck(lines):
    if not lines or lines[-1].strip().lower() != '.end':
        raise ValueError('归档台架缺少 .end')
    body = [line for line in lines[1:] if line.strip() and not line.lstrip().startswith('*')]
    for line in body:
        if not line.isascii() or line.lstrip().startswith('.') and not DIRECTIVE.match(line.lstrip()):
            raise ValueError('归档台架含不支持的 SPICE 语句')
    return ['Public catalog qualification', *body]


def replay(lines):
    from solver import solve_deck
    _, log = solve_deck(validated_deck(lines), [])
    points = sum(int(match[1]) for line in log if (match := RUN_ROWS.search(line)))
    if not points:
        raise ValueError('ngspice 没有返回数据行')
    return points


def result(row):
    sku = row['sku']
    lib = (ROOT / 'models' / (sku + '.lib')).read_text('utf-8-sig').splitlines()
    deck = (ROOT / 'testbenches' / (sku + '.cir')).read_text('utf-8-sig').splitlines()
    try:
        points = replay(deck)
    except ValueError as exc:
        return dict(product=product(row), status='test_unavailable', reason=str(exc))
    name = next(line.split()[1] for line in lib if line.lower().startswith('.subckt '))
    return dict(product=product(row), status='model_ready', source_status='随仓库分发的批量模型',
                model_family=row['model_family'],
                spec=dict(kind=row['model_family'], name=name, lib=lib, deck=deck, lab_only=True,
                          archived=True, assurance=row['assurance'], scope=row['scope'],
                          evidence={'归档测量项':row['metric'], '归档参考值':row['expected'],
                                    '归档测量值':row['actual']}),
                check=dict(passed=True, points=points),
                reader=dict(model='未调用', decision='按精确立创料号复跑随仓库分发的台架'))
