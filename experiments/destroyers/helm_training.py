"""One-shot navigation calibration for the isolated, verified Ocean room.

No targeting or firing, no client startup, no unattended match loop.
A stationary unarmed bot must be confirmed before executing the exercise.
"""
import argparse
from dataclasses import dataclass, field
import json
import time

from wows_autopilot.control_rollout import Controls
from wows_autopilot.windows_input import WindowBinding, BoundedInput, Win32Backend
from .motion import XY, centre
from .training import validated, verify_lock, latest, read, OUT, ROOT, SOURCE
from .training_input import age, TrainingSession

SCHEDULE = (
    (0,4,0), (28,4,-1), (30,4,0), (37,4,1), (39,4,0),
    (47,4,-2), (48.6,4,0), (57,4,2), (58.6,4,0), (65,4,-2),
    (77,4,0), (84,4,-2), (96,4,0), (103,4,2), (106,4,-2),
    (109,4,0), (118,2,0), (126,2,-1), (132,2,0), (137,4,2),
    (140,4,0), (147,4,1), (152,4,-1), (157,4,0), (165,0,0),
)
VALIDATION = (
    (0,4,0), (31,4,1), (33.8,4,0), (44,4,-1), (46.8,4,0),
    (54,4,2), (55.1,4,-1), (56.8,4,0), (61,0,0),
)
EXERCISES = {'marceau-control-k': SCHEDULE, 'marceau-holdout-l': VALIDATION}


def demand(t, script=SCHEDULE):
    if not 0. <= t <= 200.:
        raise ValueError('outside calibration window')
    return next(Controls(g, r) for at, g, r in reversed(script) if at <= t)


@dataclass
class Axes:
    # One outstanding step per axis. A mistaken, duplicated or unconfirmed
    # change cannot trigger further blind pulses on that axis.
    expected: list = field(default_factory=lambda: [0,0])
    pending: dict = field(default_factory=dict)
    times: list = field(default_factory=lambda: [-1., -1.])
    counts: list = field(default_factory=lambda: [0,0])

    def next(self, t, actual, desired):
        keys = []
        for i, (now, end) in enumerate(zip((actual.telegraph, actual.rudder),
                                           (desired.telegraph, desired.rudder))):
            if i in self.pending:
                if now == self.expected[i]:
                    del self.pending[i]
                elif now != self.pending[i] or t - self.times[i] > 1.0:
                    raise RuntimeError('unexpected helm input or no acknowledgement')
                else:
                    continue
            if now != self.expected[i]:
                raise RuntimeError('unowned axis change')
            if now != end and t - self.times[i] >= .22:
                if self.counts[i] >= (14,40)[i]:
                    raise RuntimeError('axis budget')
                keys.append(('sw','qe')[i][int(end>now)])
        return tuple(keys)

    def sent(self, t, key):
        if key not in ('w','s','q','e'):
            raise ValueError('only propulsion and rudder')
        i = int(key in ('q','e'))
        if i in self.pending:
            raise RuntimeError('duplicate input')
        self.pending[i] = self.expected[i]
        self.expected[i] += 1 if key in ('w','e') else -1
        self.times[i] = t
        self.counts[i] += 1


def run(tag, phase):
    plan, raw = validated(tag)
    if (tag not in EXERCISES or plan['own']!=4074649424 or plan['other']!=4284429648
            or phase not in ('ordinary','boost')):
        raise ValueError('not the specified navigation exercise')
    script = EXERCISES[tag]
    finish = script[-1][0]
    guard = TrainingSession(plan)
    verify_lock()
    io = BoundedInput(Win32Backend(WindowBinding(**read(ROOT/'evidence/live-window.json')),
                                   stop_on_escape=True))
    session = OUT / (tag+'-'+phase+'.jsonl')
    if phase=='ordinary':
        completed = (OUT/(tag+'-boost.jsonl')).read_bytes().splitlines()
        if not completed or json.loads(completed[-1]).get('kind')!='stopped':
            raise RuntimeError('previous exercise not complete')
    axes = Axes()
    origin = None
    last = -1.
    stop = False
    budget = min(198., finish + 34.)
    begin = last_data = time.monotonic()
    try:
        with session.open('x', encoding='utf8') as out:
            def note(kind, **values):
                record = json.dumps(dict(kind=kind, **values), allow_nan=False)
                out.write(record+'\n')
                out.flush()
                print(record, flush=True)
            while time.monotonic()-begin < budget:
                io.check()
                if any(io.backend.user.GetAsyncKeyState(k) & 0x8000 for k in (0x24,0x2D)):
                    raise RuntimeError('manual takeover')
                if (SOURCE/'stop.json').exists():
                    raise RuntimeError('stopped')
                row = latest(raw)
                if row is None or row['seq'] <= guard.last_seq:
                    if time.monotonic()-last_data > .6:
                        raise RuntimeError('stalled observer')
                    time.sleep(.006)
                    continue
                last_data = time.monotonic()
                if not -.02 <= age(row) < .3:
                    raise RuntimeError('observation not fresh')
                state = guard.read(row)
                own = state.self_state
                if row['slot']!=0 or row['camera']['isAnimating'] or row['torps']:
                    raise RuntimeError('changed scene')
                if origin is None:
                    if state.control!=Controls(0,0) or abs(own.speed_knots)>.5 or abs(own.rudder_fraction)>.05:
                        raise RuntimeError('not at rest')
                    expected = 55.04 if phase=='boost' else 46.2
                    if abs(own.speed_knots)>.5 or abs(row['panel']['maxSpeed']-expected)>.15:
                        raise RuntimeError('unexpected loadout')
                    if max(map(abs,centre(own)))>7. or (phase=='boost' and
                        ((centre(own)-XY(.782,3.40)).norm()>.4 or abs(own.heading_deg-145.)>3.)):
                        raise RuntimeError('unverified start')
                    origin = row['time']
                    note('initial',seq=row['seq'],t=origin,pos=centre(own),h=own.heading_deg,cap=expected)
                elapsed=row['time']-origin
                if not 0.<=elapsed<budget-1.:
                    raise RuntimeError('unexpected clock')
                if max(map(abs,centre(own)))>13. or (state.target is not None and
                        (state.target.body.point-centre(own)).norm()<3.5):
                    if not stop:
                        note('boundary',seq=row['seq'],t=elapsed)
                    stop = True
                desired=Controls(0,0) if stop else demand(elapsed, script)
                keys=axes.next(elapsed,state.control,desired)
                if keys and age(row)<.07:
                    def ready(key):
                        verify_lock()
                        if (SOURCE/'stop.json').exists() or not -.02<=age(row)<.1:
                            raise RuntimeError('not current')
                    io.helm_pulses(keys,ready,lambda key:axes.sent(elapsed,key),.052)
                if keys or elapsed-last>=12.:
                    note('state',seq=row['seq'],t=round(elapsed,3),
                         pos=[round(v,3) for v in centre(own)],speed=round(own.speed_knots,2),
                         yaw=round(own.heading_deg,2),actual=[state.control.telegraph,state.control.rudder],
                         counts=axes.counts)
                    last=elapsed
                if ((stop or elapsed>=finish+2.) and not axes.pending and state.control==Controls(0,0)
                    and abs(own.speed_knots)<.25 and abs(row['controls'][0]['value'])<.3
                    and abs(own.rudder_fraction)<.02):
                    note('boundary_stopped' if stop else 'stopped',seq=row['seq'],t=round(elapsed,3),
                         counts=axes.counts)
                    return
                time.sleep(.006)
            raise RuntimeError('end of exercise budget')
    finally:
        io.stop()


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('tag')
    ap.add_argument('phase',choices=('ordinary','boost'))
    ap.add_argument('--execute-confirmed-private-stationary',action='store_true',required=True)
    args=ap.parse_args()
    run(args.tag,args.phase)
