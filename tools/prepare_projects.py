"""Fetch pinned public LCEDA archives and convert copies with a dedicated headless session."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import argparse
import shutil
import urllib.request

SOURCES=json.loads(Path(__file__).with_name('public_projects.json').read_text('utf8'))
CODE="""
const {input,output}=__CLI__.args;
const file=await eda.sys_FileSystem.readFileFromFileSystem(input);
if (!file?.size) throw Error("unreadable project");
const project=await eda.sys_FileManager.importProjectByProjectFile(file,'JLCEDA Pro',
  {associate3DModel:false},{operation:'Offline Client Local Path',folderPath:output,fileFormat:'eprj3'});
if (!project?.uuid) throw Error("conversion failed");
return {name:project.friendlyName,bytes:file.size};
"""


def cli(*args):
    result=subprocess.run([shutil.which('lceda-pro') or 'lceda-pro',*args],
                         capture_output=True,timeout=180)
    payload=json.loads(result.stdout)
    if result.returncode or not payload.get('ok'):
        raise ValueError(str(payload.get('error','EDA CLI returned an error'))[:350])
    return payload['value']


def download(item,dest):
    if dest.is_file():
        data=dest.read_bytes()
    else:
        with urllib.request.urlopen(item['url'],timeout=90) as r:
            data=r.read(40*1024*1024)
    if sha256(data).hexdigest()!=item['sha256']:
        raise ValueError('源文件哈希不符，未覆盖现有文件')
    if not dest.exists():
        with dest.open('xb') as stream:stream.write(data)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('directory',type=Path)
    ap.add_argument('--fetch',action='store_true',help='download missing public archives')
    args=ap.parse_args()
    root=args.directory.resolve()
    root.mkdir(parents=True,exist_ok=True)
    session=None
    failures=[]
    try:
        for item in SOURCES:
            source=root/item['file']
            target=root/'converted'/item['name']
            try:
                if not args.fetch and not source.is_file():
                    raise ValueError('源文件缺失，可用 --fetch 下载清单内的公开文件')
                download(item,source)
                if target.exists():
                    if len(list(target.rglob('*.eprj3')))!=1:
                        raise ValueError('已存在不完整转换目录，请选新的输出目录')
                    print('Existing',target.name)
                    continue
                if session is None:
                    session=cli('open','--headless')['sessionId']
                target.mkdir(parents=True)
                info=cli('invoke','--session',str(session),'--code',CODE,'--timeout','120000',
                         '--args',json.dumps(dict(input=str(source),output=str(target))))
                if info['bytes']!=source.stat().st_size or len(list(target.rglob('*.eprj3')))!=1:
                    raise ValueError('转换后缺少唯一工程索引')
                print('Converted',target.name)
            except Exception as exc:
                failures.append((source.name,str(exc)))
    finally:
        if session is not None:cli('session','close','--session',str(session))
    if failures:raise SystemExit(str(failures))


if __name__=='__main__':main()
