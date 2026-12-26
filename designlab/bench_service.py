"""Bounded local live workers, isolated from the project-based legacy RC sessions."""
import secrets

from .live import Sessions, Worker


class BenchSessions(Sessions):
    def apply(self, req):
        if not isinstance(req, dict) or req.keys()-{
                'session', 'serial', 'revision', 'settings', 'until_ns', 'events', 'change', 'breaks', 'stop'}:
            raise ValueError('无法识别实验请求。')
        token = req.get('session')
        with self.lock:
            if token is None:
                if 'settings' not in req or req.get('serial', 0)!=0 or 'stop' in req:
                    raise ValueError('请先创建实验。')
                if len(self.workers)>=4:
                    raise ValueError('已有 4 个实验，请先关闭其他实验窗口。')
                worker = Worker('bench', None, module='designlab.bench')
                token = secrets.token_urlsafe(24)
                self.workers[token] = worker
                self.arm()
            else:
                worker = self.workers.get(token) if isinstance(token, str) else None
                if worker is None:
                    raise ValueError('实验已关闭或空闲超过 10 分钟，可以重放记录后继续。')
                if req.get('stop') is not True and ('settings' in req or req.get('revision')!=worker.revision
                                                     or req.get('serial')!=worker.serial):
                    raise ValueError('实验版本或顺序已改变，不能沿用旧状态。')
            if not worker.lock.acquire(blocking=False):
                raise ValueError('该实验正在计算。')
        finish = True
        try:
            if req.get('stop') is True:
                return {'done': True}
            result = worker.advance(req)
            worker.revision = result['revision']
            result['session'] = token
            finish = result['done']
            return result
        finally:
            if finish:
                with self.lock:
                    self.workers.pop(token, None)
                worker.close()
            worker.lock.release()
