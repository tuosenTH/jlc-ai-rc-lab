"""Isolate model lookup, PDF processing and ngspice from the HTTP process."""
import base64
import json
import sys

from public_model_archive import archive_index, product, result


def handle(operation, task):
    if not isinstance(task, dict) or set(task) - {'query','ai','linked_pdf','pdf_data','project','part','manual'}:
        raise ValueError('模型请求包含无效字段')
    query = task.get('query')
    if operation=='reuse':
        from manual_model import reuse
        return reuse(query)
    if operation!='manual' and 'manual' not in task and (not isinstance(query, str) or not 0 < len(query.strip()) <= 2048):
        raise ValueError('请输入有效的料号、型号或商品链接')
    pdf = None
    if task.get('pdf_data'):
        pdf = base64.b64decode(task['pdf_data'], validate=True)
        if len(pdf) > 16*1024*1024 or not pdf.startswith(b'%PDF-'):
            raise ValueError('请选择 16 MB 以内的 PDF 文件。')
    if operation=='manual' or 'manual' in task:
        if not pdf:
            raise ValueError('请选择本地 PDF')
        from manual_model import inspect, build
        if operation=='manual':
            return inspect(pdf,task.get('manual'),ai=task.get('ai') is True)
        if operation=='build':
            return build(pdf,task['manual'])
        raise ValueError('手册模型操作无效')
    wants = bool(task.get('linked_pdf') or pdf)
    sku = query.strip().upper()
    row = archive_index().get(sku)
    if row:
        from sheet_service import snapshots
        existing = any(item['code'] == sku for item in snapshots())
        # Keep the detailed curated samples and manual/AI paths available.
        if not existing and not wants and task.get('ai') is not True:
            return product(row) | {'source_status':'随仓库分发的批量模型'} if operation == 'source' else result(row)
    from link_model_assistant import load_product, public_fields, run_query
    if operation == 'source':
        p, origin = load_product(query)
        return {k:p[k] for k in ('code','mpn','brand','category','url','pdf') if k in p} | {
            'attributes':public_fields(p), 'source_status':origin}
    return run_query(query, ai=task.get('ai') is True, wants=wants, pdf=pdf)


if __name__ == '__main__':
    try:
        value = handle(sys.argv[1], json.load(sys.stdin.buffer))
        print(json.dumps(value, ensure_ascii=True, allow_nan=False))
    except (ValueError, TypeError, OSError, ImportError) as exc:
        print(json.dumps({'worker_error':str(exc)}))
