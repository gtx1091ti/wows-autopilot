"""Blind, frame-accurate comparison on the two-rack training passes.

Only controller-consumed frames enter either predictor. Later raw frames
are a scoring tape. In particular a reload time never enters a forecast.
"""
import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from math import degrees
import json
from pathlib import Path
from time import perf_counter

from .audit import percentiles
from .convergence import observed_axis, rack_yaw
from .helm_tracker import Tracker, rack_heading
from .motion import Course, XY, centre, difference, origin
from .profiles import profile
from .review import inputs
from .strike import starboard
from .training import OUT, plan_id, read
from .training_input import TrainingSession, point

PASSES = ('marceau-libertad-d', 'marceau-kleber-e', 'marceau-shimakaze-f', 'marceau-libertad-g',
          'marceau-shimakaze-h', 'marceau-kleber-i', 'marceau-libertad-j')
HORIZONS = (.12, .2, .28, .3, 1., 2.)


@dataclass(frozen=True)
class Fix:
    time: float
    pos: XY
    heading: float
    racks: tuple[XY, XY]


def fix(row, mounts):
    hull = row['poses'][str(row['self'])]
    p = point(hull['pos'])
    bases = [point(m['pos']) for m in row['modules']]
    h = rack_heading(mounts, bases, p, degrees(hull['yaw']))
    if h is None:
        raise ValueError('invalid truth geometry')
    right = [q for q in bases if (q-p).rotated(-h).x > 0]
    if len(right) != 2:
        raise ValueError('ambiguous deck geometry')
    return Fix(row['time'], p, h, tuple(sorted(right, key=lambda q: (q-p).rotated(-h).north)))


def interpolate(tape, stamps, at):
    j = bisect_left(stamps, at)
    if j == len(tape) or j == 0 or stamps[j]-stamps[j-1] > .075:
        return None
    a, b = tape[j-1], tape[j]
    k = (at-a.time)/(b.time-a.time)
    return Fix(at, a.pos+(b.pos-a.pos)*k, a.heading+difference(b.heading, a.heading)*k,
               tuple(x+(y-x)*k for x, y in zip(a.racks, b.racks)))


def errors(pose, offsets, actual):
    return [1000*(centre(pose)-actual.pos).norm(), abs(difference(pose.heading_deg, actual.heading)),
            max(1000*(origin(pose, off)-rack).norm() for off, rack in zip(offsets, actual.racks))]


def summarize(rows):
    if not rows:
        return dict(n=0)
    return dict(n=len(rows), **{label: percentiles(col) for label, col in zip(
        ('old_centre_m', 'old_angle_deg', 'old_max_tube_m',
         'centre_m', 'angle_deg', 'max_tube_m'), zip(*rows))})


def shot_sample(sample, prediction):
    """Bind a synchronized pose for offline comparison at a recorded issue.

    Present controls and measured rack directions are still authoritative.
    Only the trajectory starts with the earlier, render-aligned actuator.
    """
    from .training_input import mount_status
    if (sample.snapshot is None or prediction is None or prediction.model.base is not sample.model
            or sample.row['time'] != prediction.epoch or centre(sample.self_state) != centre(prediction.initial)):
        raise ValueError('prediction does not match the recorded issue')
    pose = replace(prediction.initial, rudder_fraction=sample.self_state.rudder_fraction)
    ship, status, detail = mount_status(sample.ship,sample.row,pose)
    if detail != sample.ready:
        raise ValueError('orientation changed launcher identity')
    return replace(sample, self_state=pose, model=prediction.model, ship=ship,
                   snapshot=replace(sample.snapshot,status=status), helm_forecast=prediction)


def alignment(sample):
    """Infer crossing from the two *measured* world directions, no prediction."""
    status = sample.snapshot.status
    camera = sample.snapshot.camera
    mounts = sorted(starboard(sample.ship), key=lambda m:m.offset.north)
    rays = [(m.offset.rotated(sample.self_state.heading_deg), status[m.key].world_yaw) for m in mounts]
    observed = observed_axis(*rays)
    if not observed:
        return None
    axis, distance = observed
    return dict(separation_deg=difference(rays[1][1],rays[0][1]), focus_m=distance*1000.,
                camera_error_deg=difference(camera,axis),
                fixed_circle_max_error_deg=max(abs(difference(yaw,rack_yaw(loc,camera,1.1769)))
                                               for loc,yaw in rays))


def compare(tag, archive, *, stride=1):
    if stride < 1:
        raise ValueError('expected positive stride')
    trace = inputs(plan_id(tag))
    plan = read(OUT/(tag+'.json'))
    session = TrainingSession(plan)
    mounts = profile(plan['own']).tubes.mounts
    start = next(i for i,x in trace.items() if 'w' in x['actions'])
    pressed = [i for i,x in trace.items() if 'press' in x['actions']]
    if len(pressed) != 2:
        raise ValueError('expected two issue observations')
    tracker = Tracker()
    forecasts, tape, receipts = [], [], {}
    counts = Counter()
    optics = {}
    runtimes = []
    phases = []
    first_read = min(trace)
    with (archive/(tag+'.jsonl')).open('rb') as stream:
        for raw in stream:
            row = json.loads(raw)
            seq = row['seq']
            if seq < first_read:
                continue
            if seq > pressed[-1]+180 or not row['active']:
                break
            if row['run'] != tag or row['session'] != plan['session']:
                raise ValueError('wrong training run')
            if seq >= start and (not tape or row['time'] > tape[-1].time):
                tape.append(fix(row, mounts))
            if seq >= pressed[0]:
                for m in row['tubes']:
                    if m.get('state') == 3:
                        receipts.setdefault(m['id'], row['time'])
            if seq > pressed[-1] or seq not in trace:
                continue
            state = session.read(row)
            tick = perf_counter()
            shadow = tracker.read(state)
            if seq < start:
                continue
            counts['read'] += 1
            if shadow is None:
                counts['unavailable'] += 1
                continue
            if counts['read'] % stride and seq not in pressed:
                continue
            cand = shadow.course(max(HORIZONS))
            runtimes.append(1000*(perf_counter()-tick))
            phases.append(shadow.phase_s)
            if seq in pressed:
                optics[seq] = alignment(state)
            old = Course(state.model, state.self_state, state.control, max(HORIZONS))
            bases = sorted(starboard(state.ship), key=lambda m:m.offset.north)
            original = tuple(m.offset for m in bases)
            realigned = tuple(v.rotated(state.self_state.heading_deg-shadow.initial.heading_deg)
                              for v in original)
            forecasts.append((seq, row['time'], original, realigned, old, cand))
    if not forecasts or len(receipts) != 2:
        raise ValueError('missing predictions or reload transitions')
    if set(optics) != set(pressed):
        raise ValueError('a release was not observed')
    stamps = [q.time for q in tape]
    report = defaultdict(list)
    issued = []
    for seq, time, original, realigned, old, cand in forecasts:
        for dt in HORIZONS:
            truth = interpolate(tape, stamps, time+dt)
            if truth is None:
                counts['missing_truth_'+str(dt)] += 1
                continue
            report[str(dt)].append(errors(old.at(dt), original, truth)+errors(cand.at(dt), realigned, truth))
        if seq in pressed:
            dt = sorted(receipts.values())[pressed.index(seq)]-time
            truth = interpolate(tape, stamps, time+dt)
            if truth is None or not 0 < dt < 1.:
                raise ValueError('unresolved release receipt')
            residual = errors(old.at(dt), original, truth) + errors(cand.at(dt), realigned, truth)
            issued.append(dict(seq=seq, measured_ack_s=dt, errors=residual, convergence=optics[seq]))
    return dict(counts=dict(counts), phase_s=percentiles(phases),
                tracker_and_2s_ms=percentiles(runtimes), issued=issued,
                scores={str(dt):summarize(report[str(dt)]) for dt in HORIZONS}), report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--archive', type=Path, default=OUT)
    p.add_argument('--stride', type=int, default=1)
    p.add_argument('--out', type=Path, required=True)
    args = p.parse_args()
    result = {'stride': args.stride, 'runs': {}}
    held = defaultdict(list)
    for tag in PASSES:
        eval_set = tag in PASSES[4:]
        record, rows = compare(tag, args.archive/('holdout' if eval_set else 'observer-raw'), stride=args.stride)
        if eval_set:
            for dt, group in rows.items():
                held[dt].extend(group)
        result['runs'][tag] = record
        print(tag, record['counts'], record['phase_s'], record['tracker_and_2s_ms'], flush=True)
    result['held'] = {dt: summarize(group) for dt, group in held.items()}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, allow_nan=False)+'\n', encoding='utf8')
    print(result['held']['0.3'])


if __name__ == '__main__':
    main()
