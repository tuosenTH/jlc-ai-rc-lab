"""One isolated ngspice interpreter per live bench. All times on the wire are integer ns."""
import ctypes as c
import hashlib
import json
import math
import sys

from solver import _open_library

END_NS = 100_000_000
MAX_SLICE_NS = 5_000_000
MAX_EVENTS = 2000
VERSION = 'rc-live/1'
COLUMNS = ['time_s', 'input_V', 'output_V', 'current_A', 'resistor_V']
DEFAULT = dict(kind='RC', source='step', r_ohm=1000, c_F=1e-6, l_H=1,
               input_V=1, freq_Hz=1000, pulse_us=1, step_ns=1000, enabled=True)


def number(value, low, high, key):
    if type(value) not in (float, int) or not low <= value <= high:
        raise ValueError(f'{key} 需要在 {low:g} 到 {high:g} 之间。')
    return float(value)


def settings(raw):
    if not isinstance(raw, dict) or raw.keys() - DEFAULT.keys():
        raise ValueError('实验参数不属于当前模板。')
    p = {**DEFAULT, **raw}
    if p['kind'] not in ('RC', 'RL') or p['source'] not in ('step', 'sine', 'pulse'):
        raise ValueError('需要选择 RC 或 RL 及受支持的输入波形。')
    if type(p['step_ns']) is not int or p['step_ns'] not in (500, 1000):
        raise ValueError('最大步长仅支持 500 或 1000 ns。')
    if type(p['enabled']) is not bool:
        raise ValueError('信号开关状态无效。')
    for key, low, high in [('r_ohm', 100, 10000), ('c_F', 1e-7, 1e-5), ('l_H', .1, 10),
                           ('input_V', -10, 10), ('freq_Hz', 10, 10000), ('pulse_us', .1, 900)]:
        p[key] = number(p[key], low, high, key)
    return p


def deck(p):
    """The source is connected to zero when muted, so neither storage element floats."""
    lines = ['RC Lab live ' + p['kind'], f"Vlevel level 0 {p['input_V'] if p['enabled'] else 0:.15g}"]
    signal = 'V(level)'
    # Small time constants and large R changes magnify state error in the voltage
    # across L. Refine isolated steps without exploding dense periodic waveforms.
    tolerance = ('reltol=1e-9 abstol=1e-13 vntol=1e-10' if p['source']=='step'
                 else 'reltol=1e-7 abstol=1e-12 vntol=1e-9')
    if p['source'] == 'sine':
        lines += [f"Vfreq freq 0 {p['freq_Hz']:.15g}", 'Vphase phase 0 0']
        signal += '*sin(6.283185307179586*time*V(freq)+V(phase))'
    elif p['source'] == 'pulse':
        lines += [f"Vgate gate 0 PULSE(0 1 50u 100n 100n {p['pulse_us']:.15g}u 1m)"]
        signal += '*V(gate)'
    lines += ['Bdrive src 0 V=' + signal, f"R1 src out {p['r_ohm']:.15g}",
              (f"C1 out 0 {p['c_F']:.15g} IC=0" if p['kind']=='RC' else f"L1 out 0 {p['l_H']:.15g} IC=0"),
              f'.options {tolerance} method=gear maxord=2',
              f".tran {p['step_ns']}n {END_NS}n 0 {p['step_ns']}n uic", '.end']
    return lines


def validate_event(change, source):
    keys = {'enabled', 'r_ohm', 'input_V'}
    if source == 'sine':
        keys.update(('freq_Hz', 'phase'))
    if not isinstance(change, dict) or not change or change.keys()-keys:
        raise ValueError('只能调节本实验的旋钮、信号源和开关。改变器件规格请重新计算。')
    if 'phase' in change and ('freq_Hz' not in change or change['phase'] not in ('keep', 'reset')):
        raise ValueError('变频时请选择相位连续或重置。')
    settings({key: value for key, value in change.items() if key!='phase'})


def instant(kind, t, vin, stored, r):
    """Algebraic one-sided limit. Do not insert a fake integration step at a switch."""
    if kind == 'RC':
        vout, amps = stored, (vin-stored)/r
    else:
        vout, amps = vin-r*stored, stored
    return [t, vin, vout, amps, vin-vout]


class Bench:
    def __init__(self, raw):
        self.p = settings(raw)
        self.initial = self.p.copy()
        self.now = self.n = self.event_count = self.slices = self.callbacks = 0
        self.phase = 0.
        self.lines = deck(self.p)
        self.revision = hashlib.sha256(json.dumps([VERSION, self.p, self.lines], sort_keys=True).encode()).hexdigest()
        self.last = instant(self.p['kind'], 0., self.source(), 0., self.p['r_ohm'])

        @c.CFUNCTYPE(c.c_int, c.c_void_p, c.c_int, c.c_int, c.c_void_p)
        def point(data, count, ident, userdata):
            self.callbacks += 1
            return 0

        @c.CFUNCTYPE(c.c_int, c.c_void_p, c.c_int, c.c_void_p)
        def init_plot(plot, ident, userdata):
            return 0

        # Both callbacks are required by ngspice for the point stream.
        self.point, self.init_plot = point, init_plot
        self.lib, self.logs, self.message = _open_library(point, init_plot)
        self.command('version')
        words = (c.c_char_p*(len(self.lines)+1))(*(s.encode('ascii') for s in self.lines), None)
        if self.lib.ngSpice_Circ(words):
            raise ValueError('未能装载实验网表。')
        self.diagnostics = [s for s in self.logs if 'stderr' in s or 'ngspice-' in s][:12]
        self.logs.clear()

    def source(self):
        if not self.p['enabled']:
            return 0.
        level = self.p['input_V']
        if self.p['source'] == 'sine':
            level *= math.sin(math.tau*self.now/1e9*self.p['freq_Hz'] + self.phase)
        elif self.p['source'] == 'pulse':
            # The gate is an actual PULSE element; use the exact same limits at a breakpoint.
            elapsed = (self.now % 1_000_000) - 50000
            level *= max(0., min(1., elapsed/100, (200+self.p['pulse_us']*1000-elapsed)/100))
        return level

    def command(self, text):
        n = len(self.logs)
        if self.lib.ngSpice_Command(text.encode('ascii')) or any(
                token in line.lower() for line in self.logs[n:]
                for token in ('stderr error', 'aborted', 'timestep too small', 'singular matrix', 'fatal error')):
            raise ValueError('ngspice 已停止，请检查工况。' + ' '.join(self.logs[-3:])[:180])

    def values(self, name):
        ptr = self.lib.ngGet_Vec_Info(name.encode('ascii'))
        if not ptr or not ptr.contents.real or not self.n < ptr.contents.length <= 400000:
            raise ValueError('求解器未返回新样点，或已达到 40 万点上限。')
        return ptr.contents.real[self.n:ptr.contents.length]

    def integrate(self, target, rows):
        if target == self.now:
            return
        stop = target/1e9
        if target < END_NS:
            self.command(f'stop when time = {stop:.15g}')
        self.command('resume' if self.n else 'run')
        if target < END_NS:
            self.command('delete all')
        self.logs.clear()
        times, vin, out = (self.values(key) for key in ('time', 'src', 'out'))
        if abs(times[-1]-stop) > 1e-13 or times[0] <= self.last[0]:
            raise ValueError('未命中指定断点，保留先前的波形。')
        cur = self.values('l1#branch') if self.p['kind']=='RL' else None
        amps = cur if cur is not None else [(a-b)/self.p['r_ohm'] for a,b in zip(vin, out)]
        if not len(times)==len(vin)==len(out)==len(amps) or self.n+len(times)!=self.callbacks:
            raise ValueError('求解器回调与原始向量长度不一致。')
        for t, x, y, i in zip(times, vin, out, amps):
            if not all(map(math.isfinite, (t, x, y, i))):
                raise ValueError('出现非有限样点。')
            rows.append([t, x, y, i, x-y])
        self.n += len(times)
        self.last = rows[-1]
        self.now = target

    def alter(self, change):
        old = self.p.copy()
        self.p.update({k:v for k,v in change.items() if k!='phase'})
        p = self.p
        commands = []
        if 'r_ohm' in change:
            commands.append(f"alter R1 = {p['r_ohm']:.15g}")
        if 'input_V' in change or 'enabled' in change:
            commands.append(f"alter Vlevel = {p['input_V'] if p['enabled'] else 0:.15g}")
        if 'freq_Hz' in change:
            start_phase = 0 if change.get('phase')=='reset' else (
                math.tau*self.now/1e9*old['freq_Hz'] + self.phase)
            self.phase = math.remainder(start_phase-math.tau*self.now/1e9*p['freq_Hz'], math.tau)
            commands.extend([f"alter Vfreq = {p['freq_Hz']:.15g}", f'alter Vphase = {self.phase:.15g}'])
        for command in commands:
            self.command(command)
        before = self.last
        stored = before[2 if p['kind']=='RC' else 3]
        self.last = instant(p['kind'], before[0], self.source(), stored, p['r_ohm'])
        self.event_count += 1
        keys = [k for k in change if k!='phase']
        return dict(at_ns=self.now, change=change, old={k:old[k] for k in keys},
                    new={k:p[k] for k in keys}, commands=commands, before=before, after=self.last)

    def advance(self, until_ns, events=None, change=None, breaks=None):
        if (type(until_ns) is not int or not self.now <= until_ns <= min(END_NS, self.now+MAX_SLICE_NS)
                or self.slices >= 12000):
            raise ValueError('每批最多 5 ms，单次实验最多 100 ms 或 12,000 批。')
        if events is None:
            events = []
        if not isinstance(events, list) or len(events)+self.event_count+int(change is not None)>MAX_EVENTS:
            raise ValueError('每次实验最多记录 2,000 个调节事件。')
        queue = ([dict(at_ns=self.now, change=change)] if change is not None else []) + events
        previous = self.now
        for event in queue:
            if (not isinstance(event, dict) or set(event) != {'at_ns', 'change'}
                    or type(event['at_ns']) is not int or not previous <= event['at_ns'] <= until_ns):
                raise ValueError('事件须按先后顺序位于当前求解区间。')
            validate_event(event['change'], self.p['source'])
            previous = event['at_ns']
        # Preserve the adaptive integrator's actual pauses when reopening a saved job.
        if breaks is None:
            breaks = []
        if (not isinstance(breaks, list) or len(breaks)>12000-self.slices
                or any(type(t) is not int or not self.now < t < until_ns for t in breaks)
                or any(a>=b for a,b in zip(breaks, breaks[1:]))):
            raise ValueError('暂停时刻须在本批时间内严格递增。')
        rows = [self.last] if not self.slices else []
        accepted = []
        i = 0
        for event in queue:
            while i < len(breaks) and breaks[i] <= event['at_ns']:
                self.integrate(breaks[i], rows)
                i += 1
            self.integrate(event['at_ns'], rows)
            accepted.append(self.alter(event['change']))
            rows.append(self.last)
        for t in breaks[i:]:
            self.integrate(t, rows)
        self.integrate(until_ns, rows)
        result = dict(now_ns=self.now, revision=self.revision, rows=rows, events=accepted,
                      controls=self.p.copy(), samples=self.n, callbacks=self.callbacks, done=self.now==END_NS)
        if not self.slices:
            result.update(settings=self.initial, diagnostics=self.diagnostics, columns=COLUMNS,
                          netlist='\n'.join(self.lines), engine=VERSION)
        self.slices += 1 + len(breaks)
        return result


def main():
    bench = None
    for line in sys.stdin.buffer:
        try:
            request = json.loads(line)
            if bench is None:
                bench = Bench(request['settings'])
            result = bench.advance(request['until_ns'], request.get('events'), request.get('change'), request.get('breaks'))
            print(json.dumps(result, allow_nan=False, separators=(',', ':')), flush=True)
            if result['done']:
                break
        except Exception as exc:
            print(json.dumps({'error': str(exc)[:300]}), flush=True)
            break


if __name__ == '__main__':
    main()
