"""Open the local DC project library. Never take over a different checkout's port."""
import argparse
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import sys
import webbrowser

ROOT = Path(__file__).resolve().parent
HOST = '127.0.0.1'
DEFAULT_PORT = 8845


def identity():
    from designlab.static_studies import DEFAULT_FILE
    values = [str(ROOT), str(DEFAULT_FILE.resolve()), sys.executable, os.environ.get('NGSPICE_DLL', '')]
    signature = sha256(json.dumps(values).encode())
    for file in [Path(__file__), ROOT/'server.py', ROOT/'solver.py', *sorted((ROOT/'designlab').glob('*.py'))]:
        signature.update(file.name.encode() + b'\0' + file.read_bytes())
    return signature.hexdigest()


def running(port, stamp):
    conn = HTTPConnection(HOST, port, timeout=.65)
    try:
        conn.request('GET', '/studies/instance')
        reply = conn.getresponse()
        return reply.status == 200 and json.loads(reply.read(256)) == {'study_server': stamp}
    except (OSError, HTTPException, ValueError):
        return False
    finally:
        conn.close()


def bind(port, stamp):
    from server import Handler, LocalServer
    class StudyServer(LocalServer):
        # SO_REUSEADDR on Windows can leave two independent servers sharing one address.
        allow_reuse_address = os.name != 'nt'

    # Check prior instances before opening another library in a new browser origin.
    for n in ([0] if port == 0 else range(port, min(port + 9, 65536))):
        try:
            server = StudyServer((HOST, n), Handler)
        except OSError as exc:
            if exc.errno not in (98, 48, 10048, 10013) and getattr(exc, 'winerror', None) not in (10048, 10013):
                raise
            if running(n, stamp):
                return None, n
            continue
        server.study_server = stamp
        return server, server.server_port
    server = StudyServer((HOST, 0), Handler)
    server.study_server = stamp
    return server, server.server_port


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=DEFAULT_PORT)
    parser.add_argument('--no-open', action='store_true', help='Print the address without opening a browser.')
    parser.add_argument('--network', action='store_true', help='Open the public two-rail power example.')
    parser.add_argument('--window', action='store_true', help='Open the common voltage comparison.')
    parser.add_argument('--coverage', action='store_true', help='Open the static coverage example.')
    parser.add_argument('--dynamic', action='store_true', help='Open the dynamic validation workbench.')
    parser.add_argument('--bench', action='store_true', help='Open the interactive RC bench.')
    parser.add_argument('--u5', action='store_true', help='Open the schematic scope bench.')
    parser.add_argument('--power', action='store_true', help='Open the dual-LDO thermal bench.')
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error('端口应在 0 至 65535 之间。')
    if os.environ.get('RC_LAB_STUDY_DIR'):
        os.environ['RC_LAB_STUDY_DIR'] = str(Path(os.environ['RC_LAB_STUDY_DIR']).resolve())
    os.chdir(ROOT)
    dll = Path(os.environ.get('NGSPICE_DLL', r'E:\KiCad\bin\ngspice.dll'))
    if not dll.is_file() and not args.power:
        print('未找到 ngspice。仍可预览图纸，复算前请设置 NGSPICE_DLL 并重新启动。', flush=True)
    server, port = bind(args.port, identity())
    path = '/design?tab=static&example=network' if args.network else '/studies'
    if args.window:
        path = '/design?tab=static&example=network&view=window'
    if args.coverage:
        path = '/design?tab=static&example=coverage&view=coverage'
    if args.dynamic:
        path = '/dynamic'
    if args.bench:
        path = '/bench'
    if args.u5:
        path = '/u5'
    if args.power:
        path = '/power'
    url = f'http://{HOST}:{port}'+path
    print('RC Lab  ' + url, flush=True)
    if server is None:
        print('已找到这份项目库的本机服务。', flush=True)
    else:
        print('请保留本窗口。按 Ctrl+C 可停止服务，项目仍保存在本机。', flush=True)
    if not args.no_open:
        try:
            webbrowser.open(url)
        except (OSError, webbrowser.Error):
            print('请复制上方地址到浏览器。', flush=True)
    if server is not None:
        with server:
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == '__main__':
    main()
