"""Local Chat Completions adapter for RC Lab's bounded, multiple-choice Qwen tasks."""
import argparse
from http.server import BaseHTTPRequestHandler,HTTPServer
import json
import os
from pathlib import Path
import time
import uuid

from model_reader import choose,engine

MODEL='Qwen2.5-0.5B-Instruct'


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.headers.get('Origin') or self.headers.get('Host')!=f'127.0.0.1:{self.server.server_port}' or self.path!='/v1/models':
            return self.send_error(404)
        body=json.dumps({'object':'list','data':[{'id':MODEL,'object':'model'}]}).encode()
        self.send_response(200)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        try:
            if self.headers.get('Origin') or self.headers.get('Host')!=f'127.0.0.1:{self.server.server_port}' or self.path!='/v1/chat/completions':
                raise ValueError()
            n=int(self.headers.get('Content-Length',0))
            if not 0<n<=65536:raise ValueError()
            request=json.loads(self.rfile.read(n))
            if request['model']!=MODEL or request.get('stream'):raise ValueError()
            task=json.loads(request['messages'][-1]['content'])
            opts=list(task['choices'].values())
            if (not isinstance(task['question'],str) or len(task['question'])>1800 or not 1<=len(opts)<=25
                or list(task['choices'])!=[chr(i+65) for i in range(len(opts))]
                or not all(isinstance(s,str) and len(s)<=1500 for s in opts)):raise ValueError()
            answer=choose(task['question'],opts)
            letter='Z' if answer['selected'] is None else chr(65+opts.index(answer['selected']))
            body=json.dumps(dict(id='chatcmpl-'+uuid.uuid4().hex,object='chat.completion',created=int(time.time()),
                model=answer['model'],system_fingerprint=answer['revision'],
                choices=[dict(index=0,finish_reason='stop',message=dict(role='assistant',content=letter))])).encode()
        except (ValueError,KeyError,IndexError,TypeError,AttributeError):
            return self.send_error(400)
        except Exception:
            return self.send_error(503)
        self.send_response(200)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',type=int,default=8814)
    args=parser.parse_args()
    service=HTTPServer(('127.0.0.1',args.port),Handler)
    engine()
    print(f'{MODEL} ready at http://127.0.0.1:{args.port}/v1',flush=True)
    service.serve_forever()
