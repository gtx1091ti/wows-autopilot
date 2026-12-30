"""Debrief a right-side training pass from positions and reload receipts.

Only for offline evidence. Shot numbers can interleave between the two mounts.
The renderer can retain a stopped ray for another second. A scored hit is a
separate client event, never inferred from the endpoint of a visible ray.
"""
from collections import defaultdict
from dataclasses import dataclass
from itertools import permutations
import argparse
import json
from pathlib import Path

from .motion import KNOT, XY, centre, origin
from .coverage import Footprint, Lane, contact_time
from .review import inputs
from .strike import starboard
from .training import OUT, read, plan_id
from .training_input import TrainingSession, point


@dataclass(frozen=True)
class Ray:
    shot: int
    start: float
    end: float
    source: XY
    final: XY

    @property
    def velocity(self):
        if self.end <= self.start:
            raise ValueError('insufficient clock range')
        return (self.final - self.source) * (1 / (self.end - self.start))

    def intercept(self, epoch, mount):
        v = self.velocity
        speed = v.norm()
        u = v * (1 / speed)
        delta = self.source - mount
        return self.start - epoch - delta.dot(u) / speed, 1000 * delta.dot(XY(u.north, -u.x))


def moving_window(shot, positions):
    if len(positions) < 2:
        raise ValueError('missing trajectory')
    i = len(positions) - 1
    while i and (positions[i][1] - positions[i-1][1]).norm() < 1.e-7:
        i -= 1
    if i == 0:
        raise ValueError('stationary entity')
    return Ray(shot, positions[0][0], positions[i][0], positions[0][1], positions[i][1])


def split(rays, mounts):
    """Choose the unique minimum-cost association, with an explicit rejection."""
    if len(mounts) != 2 or len(rays) != 6 or len({r.shot for r in rays}) != 6:
        raise ValueError('expected a complete two-rack stream')
    # D calibration relative to both measured rack receipts. The joint fit is
    # constrained to two ordered triplets, not sorted by visibility or ID.
    cost = []
    for epoch, mount in mounts:
        offsets = [r.intercept(epoch, mount) for r in rays]
        for dt, dx in ((.44, 7.5), (.58, 0.), (.865, -7.5)):
            cost.append([((t - dt) / .04)**2 + ((x - dx) / 3.)**2 for t, x in offsets])
    options = sorted((sum(cost[i][k] for i, k in enumerate(ids)), ids)
                     for ids in permutations(range(len(rays))))
    best, mapping = options[0]
    if options[1][0] - best < 1. or max(cost[i][k] for i, k in enumerate(mapping)) > 9.:
        raise ValueError('unresolved or out-of-family stream')
    return [rays[k] for k in mapping], options[1][0] - best


def extract_pass(tag, archive):
    trace = inputs(plan_id(tag))
    presses = [s for s, v in trace.items() if 'press' in v['actions']]
    if len(presses) != 2:
        raise ValueError('missing pair')
    rows, samples, times = [], {}, {}
    session = TrainingSession(read(OUT / (tag + '.json')))
    consumed = TrainingSession(session.plan)
    fly_in = min(k for k, d in trace.items() if d['actions'])
    with (archive / (tag + '.jsonl')).open('rb') as src:
        for line in src:
            raw = json.loads(line)
            seq = raw['seq']
            if seq < fly_in - 120:
                continue
            if not raw['active'] or seq > presses[1] + 1100:
                break
            if raw['run'] != tag or raw['session'] != session.plan['session']:
                raise ValueError('mixed lab sessions')
            if rows and raw['time'] <= rows[-1]['time']:
                continue
            rows.append(raw)
            if presses[0] - 230 <= seq <= presses[1] + 55:
                sample = session.read(raw)
                # Preserve every pose for physical receipt timestamps. Only
                # consumed observations may influence any decision estimate.
                decision = consumed.read(raw) if seq in trace else None
                if seq >= presses[0] - 125:
                    samples[seq] = decision if decision is not None else sample
                for m in starboard(sample.ship):
                    if sample.ready[m.key] == 3 and m.key not in times:
                        times[m.key] = (raw['time'], seq, origin(sample.self_state, m.offset))
    if len(times) != 2 or any(k not in samples for k in presses):
        raise ValueError('missing right-side reload or launch')
    reloads = sorted((t, name, seq, pos) for name, (t, seq, pos) in times.items())
    stamps = [trace[p]['game'] for p in presses]
    if (not stamps[0] < reloads[0][0] <= stamps[1] < reloads[1][0]
            or any(abs(samples[p].row['time'] - t) > .0001 for p, t in zip(presses, stamps))):
        raise ValueError('command and reload order mismatch')
    seen = defaultdict(list)
    for r in rows:
        for torp in r['torps']:
            seen[torp['shot']].append((r['time'], point(torp['pos'])))
    observed = [moving_window(k, v) for k, v in sorted(seen.items())]
    return rows, trace, samples, presses, reloads, observed


def load_pass(tag, archive):
    from .crossing import MEASURED
    rows, trace, samples, presses, reloads, observed = extract_pass(tag,archive)
    battery = samples[presses[0]].ship.tubes
    if battery.ammo_id not in MEASURED or abs(battery.speed_kn - 60.) > .01:
        raise ValueError('unmeasured timing: use stream_discovery on the unsplit recording')
    ordered, separation = split(observed, [(t, p) for t, _, _, p in reloads])
    return rows, trace, samples, presses, reloads, ordered, separation


def projection_check(ray, issue, rack, lane_index):
    """Continue a measured water bearing against the contact seen at issue.

    The client usually stops drawing the ray at the near edge, before it could
    reach the inner rectangle. This gives a counterfactual geometric crossing.
    It cannot identify which individual rays caused a scored hit.
    """
    ship_id = issue.row['poses'][str(issue.row['opponent'])]['parameter']
    hull = Footprint.centreline(ship_id, issue.target.body, issue.target.heading)
    first = ray.start - issue.row['time']
    battery = issue.ship.tubes
    # Deliberately charge a fresh arming period and deduct the distance
    # since the click from the range at first visibility.
    remaining = battery.range_km - first * ray.velocity.norm()
    if first < 0 or remaining <= 0:
        return None
    simulated = Lane(rack, lane_index, ray.source, first, ray.velocity.bearing(),
                     ray.velocity.norm(), battery.arming_s, remaining)
    t = contact_time(hull, simulated)
    if t is None:
        return None
    delta = (simulated.at(t) - hull.at(t)).rotated(-hull.facing(t))
    return dict(t_s=round(t, 4), along_m=round(1000*delta.north, 1),
                extended_s=round(t + issue.row['time'] - ray.end, 4))


def summarize(tag, archive):
    rows, trace, samples, presses, reloads, ordered, diff = load_pass(tag, archive)
    first = trace[presses[0]]['game']
    ribbons = max((r['ribbons'] for r in rows), key=len)
    results = []
    for i, (stamp, name, seq, pos) in enumerate(reloads):
        issue = samples[presses[i]]
        q = issue.row['time']
        m, = [m for m in starboard(issue.ship) if m.key == name]
        expected = min(samples.values(), key=lambda s: abs(s.row['time'] - q - .23))
        base = origin(expected.self_state, m.offset)
        group = []
        for lane_index, ray in enumerate(ordered[i*3:i*3+3]):
            d, x = ray.intercept(stamp, pos)
            old_d, old_x = ray.intercept(q, base)
            group.append(dict(id=ray.shot, visible=round(ray.start-first, 4),
                              final=round(ray.end-first, 4), speed=round(ray.velocity.norm()/KNOT, 3),
                              delay_from_ack=round(d, 4), side_m=round(x, 2),
                              fixed_delay=round(old_d, 4), fixed_side_m=round(old_x, 2),
                              projected_crossing=projection_check(ray, issue, name, lane_index)))
        results.append(dict(rack=name, command=presses[i], receipt=seq, lag=round(stamp-q, 4),
                            speed=round(issue.self_state.speed_knots, 2),
                            distance=round(1000*(issue.target.body.point-centre(issue.self_state)).norm(), 2),
                            rays=group))
    return dict(run=tag, separation=round(diff, 3), waves=results,
                hit_seconds=[round(t-first, 4) for t, code in ribbons if code == 1],
                sunk_seconds=next((round(t-first, 4) for t, code in ribbons if code == 5), None))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('tag', nargs='+')
    p.add_argument('--archive', type=Path, default=OUT/'observer-raw')
    p.add_argument('--out', type=Path, default=OUT/'streams.json')
    args = p.parse_args()
    outputs = [summarize(tag, args.archive) for tag in args.tag]
    args.out.write_text(json.dumps(outputs, indent=2, allow_nan=False) + '\n', encoding='utf8')
    for r in outputs:
        print(r['run'], [[q['id'] for q in w['rays']] for w in r['waves']],
              [w['lag'] for w in r['waves']], len(r['hit_seconds']), r['separation'])


if __name__ == '__main__':
    main()
