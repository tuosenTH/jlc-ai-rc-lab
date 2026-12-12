"""Write completed run evidence as one local file."""
import json
import secrets


def write_record(path, record):
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix('.'+secrets.token_hex(6)+'.tmp')
    try:
        temporary.write_text(json.dumps(record,ensure_ascii=False,allow_nan=False),encoding='utf8')
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
