"""Short-lived per-session solver workers. Serialize each session, never share an ngspice instance."""
import atexit
import json
from pathlib import Path
import queue
import secrets
import subprocess
import sys
import threading
import time

from .continuous import replay,score
from .inventory import source_revision
from .review import Store


class Worker:
    def __init__(self,key,revision,module='designlab.continuous'):
        self.project=key
        self.revision=revision
        self.process=subprocess.Popen([sys.executable,'-B','-m',module],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,cwd=Path(__file__).resolve().parents[1])
        self.lock=threading.Lock()
        self.queue=queue.Queue(maxsize=2)
        self.deadline=time.monotonic()+600
        self.serial=0
        self.closed=False
        def read():
            for line in self.process.stdout:
                self.queue.put(line)
            self.queue.put(b'')
        threading.Thread(target=read,daemon=True).start()

    def close(self):
        if self.closed:
            return
        self.closed=True
        if self.process.poll() is None:
            self.process.terminate()
        try:
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.process.stdin.close()
        self.process.stdout.close()

    def advance(self,params):
        if self.closed or params.get('serial',0)!=self.serial:
            raise ValueError('会话版本已改变，请从最近的暂停点继续。')
        self.process.stdin.write(json.dumps(params).encode()+b'\n')
        self.process.stdin.flush()
        try:
            result=json.loads(self.queue.get(timeout=12))
        except (queue.Empty,ValueError):
            raise ValueError('连续求解进程异常或超时，旧采样已停用。') from None
        if result.get('error'):
            raise ValueError(result['error'])
        self.deadline=time.monotonic()+600
        self.serial+=1
        result['serial']=self.serial
        return result


class Sessions:
    def __init__(self):
        self.lock=threading.Lock()
        self.workers={}
        self.timer=None
        atexit.register(self.close)

    def close(self):
        with self.lock:
            if self.timer:
                self.timer.cancel()
            for w in self.workers.values():
                w.close()
            self.workers.clear()

    def sweep(self):
        with self.lock:
            for key,w in list(self.workers.items()):
                if w.deadline<time.monotonic() and not w.lock.locked():
                    self.workers.pop(key)
                    w.close()
            self.timer=None
            if self.workers:
                self.arm()

    def arm(self):
        if self.timer is None:
            self.timer=threading.Timer(40,self.sweep)
            self.timer.daemon=True
            self.timer.start()

    def apply(self,g,req):
        if not g:
            raise ValueError('工程已关闭，请重新打开。')
        key=req['project']
        token=req.get('session')
        revision=source_revision(g)
        with self.lock:
            if not token:
                if len(self.workers)>=4:
                    raise ValueError('已有四个暂停会话，请先结束一个。')
                w=Worker(key,revision)
                token=secrets.token_urlsafe(20)
                self.workers[token]=w
                self.arm()
            else:
                w=self.workers.get(token)
                if not w or key!=w.project:
                    raise ValueError('会话已超时或工程不符。请重新开始。')
            if not w.lock.acquire(blocking=False):
                raise ValueError('该会话正在求解。')
        finish=True
        try:
            if req.get('stop') is True:
                return dict(done=True)
            if revision!=w.revision:
                raise ValueError('工程版本已变，不能复用旧状态，请重新开始。')
            result=w.advance(req)
            result.update(session=token)
            finish=result['done']
            if finish:
                from .experiments import record
                store=Store()
                _,base=store.snapshot(g)
                # Replay runs in a fresh process to keep libngspice out of the HTTP process.
                job=dict(settings=result['settings'],events=result['events'])
                p=subprocess.run([sys.executable,'-B','-m','designlab.live','--replay'],input=json.dumps(job).encode(),
                    capture_output=True,cwd=Path(__file__).resolve().parents[1],timeout=30)
                if p.returncode:
                    raise ValueError('续跑完成但独立重放失败。')
                case=json.loads(p.stdout)
                err=score(result,case)
                report=dict(title='连续 RC 交互记录',status='pass' if err<.001 else 'blocked',
                     diagnosis=f'保留会话积分状态，独立重放最大差异 {err:.6g} V。',scope=['可调电压源与固定 RC。'],
                     task=job,cases=[dict(result,session=None),case])
                result['record']=record(store,base,g,'replay',job,report)
                result['replay_error_V']=err
            return result
        finally:
            if finish:
                with self.lock:
                    self.workers.pop(token,None)
                w.close()
            w.lock.release()


if __name__=='__main__':
    spec=json.load(sys.stdin.buffer)
    print(json.dumps(replay(spec['settings'],spec['events'])))
