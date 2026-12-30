"""Compare the two offline DD responses on the same chronological windows."""
import argparse
from collections import Counter, defaultdict
from dataclasses import replace
import json
from pathlib import Path

import numpy as np

from .audit import percentiles
from .helm_archive import adjacent, packets, reconstruct, TICK
from .helm_response import supported
from .motion import Change, Course, centre, difference
from .observations import Grade, observe, recordings

STEPS = (2, 7, 14)
COLUMNS = ('original', 'state_only', 'candidate', 'original_given_orders', 'candidate_given_orders')


def forecasts(obs, current, trace, horizons):
    """Finish all blind forecasts before asking for any future command.

    State-only and candidate share the new initial conditions. The last
    two paths answer the different question of a specified helm program.
    """
    duration = max(horizons)*TICK
    def run(o, changes=()):
        path = Course(o.model, o.motion, o.controls, duration, changes, step=TICK/3)
        return {n: path.at(n*TICK) for n in horizons}

    old = run(obs)
    state = run(replace(current, model=current.model.base))
    predicted = run(current)
    changes = [Change(j*TICK, rudder=p.order)
               for j, p in enumerate(trace[1:]) if p.order != trace[j].order]
    given_old = run(obs, changes) if changes else old
    given = run(current, changes) if changes else predicted
    return [old, state, predicted, given_old, given]


def audit(folder, swift=(), *, stride=1):
    if stride < 1:
        raise ValueError('invalid stride')
    counts = Counter()
    scores = defaultdict(list)
    spans = {}
    for ship, name, models, raw in recordings(folder, swift):
        model, angle, *_ = models[False]
        if not supported(model):
            continue
        counts['records'] += 1
        truth = Grade(raw)
        grid = list(packets(raw['pose'], raw['rudder'], model.parameters.rudder_rate_per_second, angle))
        seen = 0
        for i in range(3, len(grid), stride):
            epoch = grid[i].time
            counts['rows'] += 1
            base = observe(raw, epoch, models)
            if base is None:
                counts['not_forward_or_short'] += 1
                continue
            candidate = reconstruct(base, grid[i-2:i+1], models[base.boost][4])
            if not candidate:
                counts['insufficient_motion_history'] += 1
                continue
            counts[candidate.speed_source] += 1
            trace = grid[i:i+max(STEPS)+4]
            ahead = 0
            for a, b in zip(trace, trace[1:]):
                if not adjacent(a.interval, b.interval):
                    break
                ahead += 1
            allowed = [n for n in STEPS if n <= ahead]
            for n in STEPS:
                counts[f'skipped_{n}'] += int(n > ahead)
            if not allowed:
                continue
            seen += 1
            results = forecasts(base, candidate, trace[:max(allowed)+1], allowed)
            for n in allowed:
                helm = any(p.order != trace[0].order for p in trace[1:n+1])
                same = not helm and not truth.changed(epoch, trace[n].time - epoch)
                labels = ['all', name, 'held' if same else 'changed']
                if helm:
                    labels.append('new_helm')
                if abs(candidate.motion.yaw_rate_deg_s) >= 5:
                    labels.append('turning')
                if candidate.motion.speed_knots >= 45:
                    labels.append('fast')
                stamps = [('movement', trace[n].time)]
                if (truth.valid(epoch, n*TICK)
                        and epoch+n*TICK <= grid[min(i+ahead, len(grid)-1)].time):
                    stamps.append(('elapsed', epoch+n*TICK))
                for clock, stamp in stamps:
                    target, heading = truth.at(stamp)
                    row = [(1000*(centre(s[n])-target).norm(), abs(difference(s[n].heading_deg, heading)))
                           for s in results]
                    for label in labels:
                        scores[ship, clock, n, label].append(row)
        spans[name] = seen
    if not scores:
        raise ValueError('no supported data')
    report = dict(counts=dict(counts), records=spans, quantiles=['p50','p90','p99'],
                  step_s=TICK, stride=stride, ships={})
    for (ship, clock, n, label), rows in scores.items():
        group = report['ships'].setdefault(str(ship), {}).setdefault(clock, {}).setdefault(str(n), {})
        mat = np.array(rows)
        group[label] = dict(n=len(rows), **{
            col: dict(m=percentiles(mat[:, j, 0]), deg=percentiles(mat[:, j, 1]))
            for j, col in enumerate(COLUMNS)})
    return report


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--samples', required=True, type=Path)
    p.add_argument('--swift-hull', type=int, action='append', default=[])
    p.add_argument('--out', required=True, type=Path)
    p.add_argument('--stride', type=int, default=1)
    args = p.parse_args()
    data = audit(args.samples, args.swift_hull, stride=args.stride)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(data, indent=2, allow_nan=False)+'\n', encoding='utf8')
    print(data['counts'])
    for ship, groups in data['ships'].items():
        for stamp, steps in groups.items():
            for n, rows in steps.items():
                row = rows['all']
                print(ship, stamp, n, row['n'], {k: [row[k][w][1] for w in ('m','deg')] for k in COLUMNS})
