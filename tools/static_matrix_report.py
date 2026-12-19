"""Pack already computed multi-case reviews into a portable offline HTML file."""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'designlab'
SCRIPTS = ('schematic_view.js', 'dc_overlay.js', 'static_review.js', 'static_matrix.js')


def entry(data, title, note=''):
    if isinstance(data, dict) and data.get('format') == 'rc-lab-static-selection-v1':
        required = {'key', 'batch', 'revision', 'summary', 'targets', 'selection', 'points', 'cases',
                    'ref', 'scope', 'request', 'conflict', 'search', 'old_ohm', 'order', 'baseline'}
        if (not required <= data.keys() or not isinstance(data.get('candidates'), list)
                or not 1 <= len(data['candidates']) <= 64 or not isinstance(data['points'],list)
                or not 2 <= len(data['points']) <= 48 or any(
                    not isinstance(c, dict) or not isinstance(c.get('points'), list)
                    or len(c['points']) != len(data['points']) for c in data['candidates'])):
            raise ValueError(str(title)+' 缺少有效的标准阻值或偏差点记录。')
        return dict(title=str(title), note=str(note), data=data)
    if (not isinstance(data, dict) or data.get('format') != 'rc-lab-static-matrix-v1'
            or not isinstance(data.get('cases'), list) or not 2 <= len(data['cases']) <= 16
            or not {'batch', 'revision', 'targets', 'summary', 'scope', 'choices'} <= data.keys()
            or any(not isinstance(row, dict) or not {'before', 'name', 'notes'} <= row.keys()
                   or row['before'].get('revision') != data['revision'] for row in data['cases'])):
        raise ValueError(str(title) + ' 缺少同一图纸版本的多工况结果，请使用“工况对比结果”中的“导出 JSON”。')
    return dict(title=str(title), note=str(note), data=data)


def html(entries):
    if not entries:
        raise ValueError('请至少提供一组多工况记录。')
    payload = json.dumps(entries, ensure_ascii=False, allow_nan=False, separators=(',', ':')).replace('<', r'\u003c')
    css = (ROOT / 'workbench.css').read_text('utf8')
    js = '\n'.join((ROOT / p).read_text('utf8') for p in SCRIPTS)
    return """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>RC Lab · 多工况电路审查</title><style>""" + css + """</style></head><body>
<div id="archive" class="mxArchive"></div>
<script type="application/json" id="records">""" + payload + """</script>
<script>""" + js + """
RCMatrix.archive(document.getElementById('archive'),JSON.parse(document.getElementById('records').textContent));
</script></body></html>"""


def create(files, output):
    entries = [entry(json.loads(p.read_text('utf-8-sig')), p.stem) for p in files]
    output.write_bytes(html(entries).encode('utf8'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('files', nargs='+', type=Path)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    create(args.files, args.out)
