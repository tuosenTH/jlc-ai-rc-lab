"""Input envelopes for local EasyEDA Pro native projects."""
from pathlib import PurePosixPath
import base64,binascii
import json,re

MAX_NATIVE=20*1024*1024
ALLOWED=re.compile(r'\.(?:eprj3|esch2|epcb2|esym2?|edev2?|ecfg|evar|elib2?)\Z',re.I)
def unpack_native(raw):
 return _unpack_files(json.loads(raw))


def _unpack_files(rawobj):
 if not isinstance(rawobj,dict) or set(rawobj)!={'name','files'} or not isinstance(rawobj['files'],dict):
  raise ValueError('必须提交完整的工程文件夹')
 allfiles=rawobj['files'];out={};fold=set();total=0
 if not 1<=len(allfiles)<=240:raise ValueError('原理图及库文件不得超过 240 个')
 for path,v in allfiles.items():
  if not isinstance(path,str) or len(path)>300 or '\\' in path or '\0' in path or path.startswith('/') or ':' in path or not ALLOWED.search(path):
   raise ValueError('工程内的文件路径或类型无效')
  p=PurePosixPath(path)
  if path!=p.as_posix() or any(x in ('.','..') for x in p.parts) or path.casefold() in fold:
   raise ValueError('检测到无效或重复的工程内路径')
  if not isinstance(v,str) or len(v)>28*1024*1024:raise ValueError('工程文件过大')
  try:out[path]=base64.b64decode(v,validate=True)
  except (ValueError,binascii.Error):raise ValueError('工程文件编码无效')
  total+=len(out[path])
  if total>MAX_NATIVE:raise ValueError('工程原理图及库文件合计超过 20 MB')
  fold.add(path.casefold())
 roots=[x for x in out if '/' not in x and x.lower().endswith('.eprj3')]
 if len(roots)!=1:raise ValueError('请选择仅包含一个 .eprj3 索引的工程根文件夹')
 if not any(x.lower().endswith('.esch2') for x in out):raise ValueError('未找到 .esch2 原理图')
 return out
def import_native(which,raw):
 if which=='eprj3':
  from import_eprj3 import import_eprj3
  return import_eprj3(unpack_native(raw))
 if which=='eprj2':
  if len(raw)>MAX_NATIVE or not raw.startswith(b'SQLite format 3\0'):raise ValueError('请选择 20 MB 以内的 .eprj2 文件')
  from import_eprj2 import import_eprj2
  return import_eprj2(raw)
 raise ValueError('工程格式无效')


def import_web_document(which, raw, *, editor):
    if which != 'eprj3':
        return import_native(which, raw)
    from import_eprj3 import import_eprj3, schematic_groups, select_schematic
    body = json.loads(raw)
    if not isinstance(body, dict):
        raise ValueError('工程请求格式无效')
    # Older editor clients expect the whole document for editing and archiving.
    ask = 'schematicGroup' in body or not editor
    selection = body.pop('schematicGroup', None)
    document = import_eprj3(_unpack_files(body))
    if not ask:
        return document
    groups = schematic_groups(document)
    if selection is None:
        if len(groups) > 1:
            return {'schematicGroups': groups}
        selection = groups[0]['name']
    return select_schematic(document, selection)
