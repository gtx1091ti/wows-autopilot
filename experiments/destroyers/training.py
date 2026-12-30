"""Manual lab runner. Only a bounded foreground 1v1 Ocean duel may run.

No port automation, focus recovery, configuration changes or requeue. Preparation
writes a single-use observation plan. A separate invocation is required for a
pass after visual verification of the narrow spread and the two participants.
"""
import argparse
from datetime import datetime
from collections import Counter
from dataclasses import asdict
from pathlib import Path
import json
import math
import re
import time

from .training_input import TrainingSession, SOURCE, age
from .pass_controller import StarboardPass
from .pursuit import KEY_INTERVAL
from .motion import difference, centre
from wows_autopilot.control_rollout import Controls
from .clearance import Scene
from .strike import starboard
from .profiles import audited, profile
from wows_autopilot.windows_input import BoundedInput, Win32Backend, WindowBinding

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'output/destroyer-lab/live'
LOCK = ROOT.parent / 'wows_autopilot/output/wp-reports/desktop.lock'


def read(path):
    return json.loads(path.read_bytes())


def plan_id(text):
    if not re.fullmatch('[a-z0-9-]{1,36}', text):
        raise ValueError('bad trial name')
    return text


def prepare(tag, own, other):
    tag = plan_id(tag)
    if (SOURCE / (tag + '.jsonl')).exists() or (SOURCE / 'stop.json').exists():
        raise ValueError('already used or observation stopped')
    starboard(profile(own))
    if str(other) not in audited()['waterlines']:
        raise ValueError('no measured training target')
    remote = SOURCE / 'Main.py'
    if remote.read_bytes() != Path(__file__).with_name('observer').joinpath('Main.py').read_bytes():
        raise ValueError('lab observer mismatch')
    current = read(SOURCE / 'status.json')
    if current['state'] not in ('loaded', 'stopped') or current['inputs'] != 0:
        raise ValueError('observer busy')
    data = dict(run=tag, own=own, other=other, session=current['session'])
    OUT.mkdir(parents=True, exist_ok=True)
    target = OUT / (tag + '.json')
    with target.open('x', encoding='utf8') as output:
        json.dump(data, output)
    (SOURCE / 'plan.json').write_bytes(target.read_bytes())
    print('single training capture staged', data)


def latest(path):
    with path.open('rb') as f:
        f.seek(0, 2)
        size = f.tell()
        if not size:
            return None
        f.seek(max(0, size - 131072))
        raw = f.read()
    lines = raw.split(b'\n')
    if len(lines) < 2:
        return None
    return json.loads(lines[-2])


def verify_lock():
    claim = read(LOCK)
    expires = datetime.fromisoformat(claim['started_utc']).timestamp() + claim['expected_seconds']
    if (claim.get('owner') != 'codex-live' or not claim['purpose'].startswith('dd-ocean-duel-')
            or time.time() >= expires):
        raise RuntimeError('no current lab ownership')


def validated(tag):
    plan = read(OUT / (plan_id(tag) + '.json'))
    if (plan['run'] != tag or read(SOURCE / 'plan.json') != plan or
        (SOURCE / 'Main.py').read_bytes() != Path(__file__).with_name('observer').joinpath('Main.py').read_bytes()):
        raise ValueError('arming mismatch')
    return plan, SOURCE / (tag + '.jsonl')


def run(tag, axis, offset, *, execute=False, narrow=False, limit=90., launch_delay=.13, reference_session=None, pursuit=False, auto_slot=False):
    from .strike import Budget
    if not 1 <= limit <= 150 or not .5 <= offset <= 1.35:
        raise ValueError('invalid experiment extent')
    plan, path = validated(tag)
    if reference_session is not None:
        from .stationary import reference, ingest
        plan['probe_session'] = reference_session
        if plan['other'] != 4284429648:
            raise ValueError('stationary study is limited to the confirmed large practice target')
        path = OUT / (tag + '-reference.jsonl')
    session = TrainingSession(plan)
    start = time.monotonic()
    last_seen = start
    last_aim = last_helm = last_gear = last_log = last_lock = -1.
    counts = Counter()
    driver = StarboardPass(axis, right=offset, pursuit=pursuit, automatic_slot=auto_slot, scene=Scene((), ()), budget=Budget(trigger=launch_delay, time_error=.025))
    io = None
    output = OUT / (tag + '-' + ('pass' if execute else 'observe') +
                    '-' + str(time.time_ns()) + '.jsonl')
    if execute:
        if not narrow or not math.isfinite(axis):
            raise ValueError('narrow spread confirmation and axis required')
        verify_lock()
        binding = WindowBinding(**read(ROOT / 'evidence/live-window.json'))
        io = BoundedInput(Win32Backend(binding, stop_on_escape=True))
        io.check()
    with output.open('x', encoding='utf8') as f:
        def emit(kind, **values):
            f.write(json.dumps(dict(kind=kind, **values), allow_nan=False) + '\n')
            f.flush()

        def check():
            io.check()
            if any(io.backend.user.GetAsyncKeyState(key) & 0x8000 for key in (0x2D, 0x24)):
                raise RuntimeError('operator takeover')
            if (SOURCE / 'stop.json').exists():
                raise RuntimeError('stop requested')

        try:
            print('training', tag, 'separate controller', execute, output.name, flush=True)
            initial = None
            stop_since = None
            aligned_unlocked_since = None
            last_phase = None
            initial_slot = None
            restore_at = None
            stable = 0
            while time.monotonic() - start < limit:
                now = time.monotonic()
                if execute:
                    check()
                    if now - last_lock > .5:
                        verify_lock()
                        last_lock = now
                if reference_session:
                    try:
                        row = reference(plan, 'dd-static-' + tag)
                    except (OSError, json.JSONDecodeError):
                        row = None
                else:
                    row = latest(path)
                if not row or row['seq'] <= session.last_seq:
                    if now - last_seen > .65:
                        raise RuntimeError('telemetry has stopped')
                    time.sleep(.005)
                    continue
                if (not row.get('active') and initial is not None
                        and row.get('run') == tag and row.get('session') == plan['session']
                        and row.get('info', {}).get('battleType') == 'TrainingBattle'):
                    emit('battle_end', sequence=row['seq'], reason='client_end',
                         confirmed=sorted(driver.used))
                    print('client ended training', sorted(driver.used), flush=True)
                    break
                lag = age(row)
                if reference_session and .105 < lag < .63:
                    time.sleep(.012)
                    continue
                if not -.015 <= lag <= .35:
                    raise RuntimeError('old training observation: ' + str(lag))
                sa = ingest(session, row) if reference_session else session.read(row)
                if reference_session:
                    with path.open('a', encoding='utf8') as record:
                        record.write(json.dumps(row) + '\n')
                last_seen = now
                own = sa.self_state
                if initial is None:
                    initial = row['time']
                if initial_slot is None:
                    initial_slot = row['slot']
                if restore_at is not None:
                    if row['slot'] == initial_slot:
                        emit('restored', sequence=row['seq'], slot=row['slot'])
                        print('initial slot restored', flush=True)
                        break
                    if now - restore_at > 1.2:
                        raise RuntimeError('unconfirmed main slot return')
                    continue
                if execute and (row['slot'] not in ((0, 2) if auto_slot else (2,)) or
                                (row['camera']['isAnimating'] and not auto_slot)):
                    raise RuntimeError('weapon or camera context changed')
                order = driver.step(sa, narrow_verified=narrow)
                if order.phase == 'exit' and stop_since is None:
                    stop_since = now
                snap = sa.snapshot
                dx = 0
                actions = []
                if snap and order.yaw is not None:
                    error = difference(order.yaw, snap.camera)
                    # Feedback from each new camera read. Small steps cannot
                    # displace by more than the observed residual.
                    if abs(error) > .10 and now - last_aim >= .025:
                        dx = (round(max(-180., min(180., error * 15.897 * .96))) if reference_session
                              else round(max(-54., min(54., error * 15.897 * .46))))
                # Only request a lock once, after a stable target in the centre
                # has not acquired automatically. Never toggle an existing lock.
                if (snap and order.phase == 'acquire' and not snap.lock
                        and order.yaw is not None and abs(difference(order.yaw, snap.camera)) < 1.
                        and not driver.shots):
                    if aligned_unlocked_since is None:
                        aligned_unlocked_since = now
                else:
                    aligned_unlocked_since = None
                cue = (order.phase, order.reason)
                if cue != last_phase or now - last_log > 3:
                    print(row['seq'], round(row['time'] - initial, 2), order.phase, order.reason,
                          [sa.control.telegraph, sa.control.rudder], round(own.speed_knots, 1),
                          round(own.heading_deg, 1), round((sa.target.body.point - centre(own)).norm(), 3)
                          if sa.target else None, 'receipts', sorted(driver.used), flush=True)
                    last_phase = cue
                    last_log = now
                def current():
                    if not -.015 <= age(row) < .105:
                        raise RuntimeError('fresh frame required at actuation')
                if execute and age(row) < .09:
                    if order.slot == 2:
                        if (not auto_slot or row['slot'] != 0 or counts['select'] or driver.shots
                                or row['camera']['isAnimating']):
                            raise ValueError('invalid preparation transition')
                        io.key_pulse('3', .045, before_press=current)
                        driver.switched(row['time'])
                        counts['select'] += 1
                        actions.append('3')
                    elif order.click:
                        if not snap or not snap.lock or row['slot'] != 2 or counts['press'] >= 2:
                            raise ValueError('scope denies press')
                        check()
                        io.click(duration=.04, before_press=current)
                        driver.sent(sa)
                        actions.append('press')
                        counts['press'] += 1
                    elif (aligned_unlocked_since is not None and now - aligned_unlocked_since > .5
                          and counts['lock'] == 0 and type(row['lock']) is int and not (row['lock'] & 4)):
                        io.key_pulse('x', .05, before_press=current)
                        counts['lock'] += 1
                        actions.append('x')
                    elif dx and counts['aim'] < 2400:
                        current()
                        remaining = dx
                        while remaining:
                            delta = max(-60, min(60, remaining))
                            io.aim_step(delta, 0)
                            remaining -= delta
                            if remaining:
                                time.sleep(.012)
                        last_aim = now
                        actions.append(['aim', dx])
                        counts['aim'] += 1
                    if (order.helm is not None and sa.control.rudder != order.helm and
                            now - last_helm >= KEY_INTERVAL and age(row) < .072):
                        if counts['helm'] >= 45:
                            raise RuntimeError('helm limit')
                        key = 'e' if sa.control.rudder < order.helm else 'q'
                        io.key_pulse(key, .05, before_press=current)
                        actions.append(key)
                        last_helm = now
                        counts['helm'] += 1
                    if (order.gear is not None and sa.control.telegraph != order.gear and
                            now - last_gear >= KEY_INTERVAL and age(row) < .072):
                        if counts['gear'] >= 14:
                            raise RuntimeError('gear limit')
                        key = 'w' if sa.control.telegraph < order.gear else 's'
                        io.key_pulse(key, .05, before_press=current)
                        actions.append(key)
                        last_gear = now
                        counts['gear'] += 1
                emit('tick', sequence=row['seq'], game=row['time'], age=lag,
                     order=asdict(order), actions=actions, used=sorted(driver.used),
                     velocity=sa.target.body.velocity if sa.target else None,
                     target_turn=sa.target.body.turn_dps if sa.target else None)
                if stop_since is not None:
                    stable = stable + 1 if (sa.control == Controls(0, 0) and abs(own.speed_knots) < .5) else 0
                    if (stable >= 3 and now - stop_since >= 9.) or now - stop_since > 40:
                        if (execute and stable >= 3 and auto_slot and initial_slot == 0 and
                                driver.stopped == 'both_reloads' and counts['select'] == 1
                                and row['slot'] == 2 and not counts['restore']
                                and not row['camera']['isAnimating'] and age(row) < .09):
                            io.key_pulse('1', .045, before_press=current)
                            counts['restore'] += 1
                            restore_at = time.monotonic()
                            emit('restore_requested', sequence=row['seq'])
                            continue
                        break
                time.sleep(.003)
        finally:
            if io is not None:
                io.stop()
            emit('end', counts=dict(counts), reason=driver.stopped, confirmed=sorted(driver.used))
            print('released', dict(counts), driver.stopped, sorted(driver.used), flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('tag')
    p.add_argument('--prepare', metavar=('OWN', 'OTHER'), type=int, nargs=2)
    p.add_argument('--axis', type=float, default=0.)
    p.add_argument('--offset', type=float, default=.88)
    p.add_argument('--seconds', type=float, default=90.)
    p.add_argument('--narrow-observed', action='store_true')
    p.add_argument('--execute-one-pass', action='store_true')
    p.add_argument('--stationary-session')
    p.add_argument('--pursuit', action='store_true')
    p.add_argument('--auto-slot', action='store_true')
    a = p.parse_args()
    if a.prepare:
        if a.execute_one_pass:
            raise ValueError('separate verification required')
        prepare(a.tag, *a.prepare)
    else:
        run(a.tag, a.axis, a.offset, execute=a.execute_one_pass,
            narrow=a.narrow_observed, limit=a.seconds, reference_session=a.stationary_session, pursuit=a.pursuit, auto_slot=a.auto_slot)


if __name__ == '__main__':
    main()
