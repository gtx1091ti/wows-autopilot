"""Correlate a controlled pass, not a damage oracle. Reads local lab logs only."""
from collections import Counter, defaultdict
import argparse
import json
import math
from pathlib import Path

from .training import OUT, SOURCE, plan_id
from .training_input import point
from .motion import KNOT


def inputs(tag):
    result = {}
    for file in sorted(OUT.glob(tag + '-pass-*.jsonl')):
        for raw in file.open(encoding='utf8'):
            d = json.loads(raw)
            if d.get('kind') == 'tick':
                result[d['sequence']] = d
    return result


def review(tag, archive=None):
    tag = plan_id(tag)
    path = (archive or SOURCE) / (tag + '.jsonl')
    trace = inputs(tag)
    stamps = []
    states = Counter()
    samples, releases, changes = [], [], []
    previous = {}
    tracks = defaultdict(list)
    hitlog = []
    participants = set()
    evidence = []
    origin = None
    last_alive = None
    seen_lock = False
    for line in path.open(encoding='utf8'):
        if not line.endswith('\n'):
            continue
        r = json.loads(line)
        if not r.get('active'):
            continue
        if r.get('run') != tag or r['info']['battleType'] != 'TrainingBattle':
            raise ValueError('mixed capture')
        seq, t = r['seq'], r['time']
        if origin is None:
            origin = t
        if stamps and t <= stamps[-1]:
            continue
        stamps.append(t)
        me, enemy = r['poses'][str(r['self'])], r['poses'].get(str(r['opponent']))
        h = math.degrees(me['yaw'])
        if enemy:
            participants.add((me['parameter'], enemy['parameter']))
            other = point(enemy['pos'])
            own = point(me['pos'])
            phi = math.degrees(enemy['yaw'])
            dist = (other - own).norm()
            last_alive = (t, enemy['hp'])
            for ray in r['torps']:
                at = point(ray['pos'])
                gap = (at - other).rotated(-phi)
                tracks[ray['shot']].append((t, at, gap))
        # The observer repeats its cumulative list. Two hits in one tick can
        # have identical timestamps and ribbon IDs.
        ribbons = [tuple(v) for v in r.get('ribbons', [])]
        if len(ribbons) > len(hitlog):
            hitlog = ribbons
        flags = r.get('lock') or 0
        locked = bool(flags & 4)
        if seen_lock != locked:
            changes.append([round(t - origin, 3), 'lock', flags])
        seen_lock = locked
        for tube in r['tubes']:
            key = tube['index']
            state = tube['state']
            if previous.get(key) != state:
                changes.append([round(t - origin, 3), key, previous.get(key), state])
                if state == 3 and previous.get(key) == 1:
                    releases.append([round(t - origin, 3), key, round(math.degrees(tube['yaw']) % 360, 3)])
                previous[key] = state
        log = trace.get(seq)
        if not log:
            continue
        dec = log['order']
        phase = dec['phase']
        states[phase + '/' + dec['reason']] += 1
        if not enemy:
            continue
        ang = math.degrees(r['camera']['yaw'])
        cmd = [z for z in log['actions'] if isinstance(z, str)]
        sp = next(s['value'] for s in r['controls'] if s['type'] == 0)
        item = dict(seq=seq, t=round(t - origin, 3), d=round(dist, 4), speed_hud=round(sp, 2),
                    heading=round(h % 360, 2), target_heading=round(phi % 360, 2),
                    camera=round(ang % 360, 2), lock=flags, near=phase, reason=dec['reason'],
                    margin=dec['reserve'], actions=cmd)
        if 'press' in cmd or (dist < 2. and (
                not evidence or evidence[-1]['near'] != phase or t - origin - evidence[-1]['t'] >= .5)):
            evidence.append(item)
        samples.append(dist)
    if len(stamps) < 2:
        raise ValueError('no active samples')
    result = dict(seconds=round(stamps[-1] - origin, 3), active=len(stamps), pairs=sorted(participants),
                  hz=round((len(stamps) - 1) / (stamps[-1] - origin), 2), phases=dict(states),
                  last_target=last_alive, minimum_km=round(min(samples), 4) if samples else None,
                  inputs=[r for r in evidence if 'press' in r['actions']],
                  reloads=releases, events=changes, ribbons=sorted(hitlog), close=evidence)
    individual = []
    for shot, rows in sorted(tracks.items()):
        stop = len(rows) - 1
        while stop > 0 and (rows[stop][1] - rows[stop - 1][1]).norm() < 1e-7:
            stop -= 1
        start, end = rows[0], rows[stop]
        seconds = end[0] - start[0]
        velocity = (end[1] - start[1]) * (1 / seconds) if seconds > 0 else None
        individual.append(dict(shot=shot, n=len(rows), start_s=round(start[0] - origin, 3),
                last_s=round(end[0] - origin, 3),
                retained_s=round(rows[-1][0] - end[0], 3),
                degrees=round(velocity.bearing(), 3) if velocity and velocity.norm() > .001 else None,
                kn=round(velocity.norm() / KNOT, 2) if velocity else None,
                last_body_xy_m=[round(n * 1000, 2) for n in end[2]]))
    result['tracks'] = individual
    return result


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('tag')
    p.add_argument('--archive', type=Path)
    args = p.parse_args()
    report = review(args.tag, args.archive)
    (OUT / (args.tag + '-review.json')).write_text(json.dumps(report, indent=2), encoding='utf8')
    print({k: v for k, v in report.items() if k not in ('close', 'events')})
