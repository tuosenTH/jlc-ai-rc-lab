"""Retrieve the two reviewed manuals for the optional PDF regression."""
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pdf_fit import REVIEWED
from pdf_sources import fetch_public_pdf
from sheet_service import snapshots


def fetch():
    folder = ROOT / 'work' / 'datasheets' / 'pdf'
    folder.mkdir(parents=True, exist_ok=True)
    products = {row['code']: row for row in snapshots()}
    for code, (_, digest) in REVIEWED.items():
        path = folder / (code + '.pdf')
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
            continue
        blob = fetch_public_pdf(products[code])
        if hashlib.sha256(blob).hexdigest() != digest:
            raise ValueError('手册版本已变化，请复核 ' + code)
        temporary = path.with_suffix('.tmp')
        temporary.write_bytes(blob)
        temporary.replace(path)
    print('PDF references:', len(REVIEWED))


if __name__ == '__main__':
    fetch()
