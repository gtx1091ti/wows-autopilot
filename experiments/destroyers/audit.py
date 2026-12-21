"""Score forward-only forecasts. No game client, no hidden telegraph oracle."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

import numpy as np

from .motion import centre, difference
from .observations import Grade, HORIZONS, observe, recordings


def percentiles(values):
    return [round(float(x), 4) for x in np.percentile(values, [50, 90, 99])]


def samples(folder, callback=None, swift_hulls=()):
    scores = defaultdict(list)
    counts = Counter()
    for ship, key, models, sample in recordings(folder, swift_hulls):
        truth = Grade(sample)
        counts['records'] += 1
        counts['poses'] += len(truth.t)
        for epoch in truth.t:
            obs = observe(sample, epoch, models)
            if obs is None:
                counts['not_forward_or_insufficient_history'] += 1
                continue
            counts['forward'] += 1
            counts[obs.speed_source] += 1
            initial = obs.motion
            over = initial.speed_knots > obs.cap + .25
            counts['above_static_cap'] += int(over)
            pred = obs.predictions(max(HORIZONS))
            static = obs.static().predictions(max(HORIZONS)) if obs.model is not obs.static_model else pred
            counts['steady_overspeed'] += int(static is not pred)
            replay = truth.recorded_helm(obs, max(HORIZONS), models[obs.boost][1]) or pred
            if callback is not None:
                callback(ship, key, obs, pred, truth)
            for dt in HORIZONS:
                state = pred.at(dt)
                projected = centre(state)
                straight = obs.straight(dt)
                if not truth.valid(epoch, dt):
                    counts[f'unscored_{dt}'] += 1
                    continue
                actual, heading = truth.at(epoch + dt)
                changed = truth.changed(epoch, dt)
                error = [(actual - centre(initial)).norm() * 1000, (actual - straight).norm() * 1000,
                         (actual - projected).norm() * 1000,
                         abs(difference(initial.heading_deg, heading)),
                         abs(difference(initial.heading_deg + initial.yaw_rate_deg_s * dt, heading)),
                         abs(difference(state.heading_deg, heading)),
                         (actual - centre(static.at(dt))).norm() * 1000,
                         (actual - centre(replay.at(dt))).norm() * 1000,
                         abs(difference(replay.at(dt).heading_deg, heading))]
                groups = ['all', 'changed' if changed else 'held', 'record_' + key,
                          'boost' if obs.boost else 'base', 'over_cap' if over else 'within_cap']
                if abs(initial.yaw_rate_deg_s) >= 5:
                    groups.append('turning')
                if abs(initial.rudder_fraction - obs.controls.rudder / 2) > .2:
                    groups.append('rudder_transit')
                if initial.speed_knots >= 45:
                    groups.append('fast')
                if obs.controls.telegraph < 0:
                    groups.append('negative_thrust')
                for group in groups:
                    scores[ship, group, dt].append(error)
    if not scores:
        raise ValueError('no matching replay windows')
    result = {'counts': dict(counts), 'quantiles': ['p50', 'p90', 'p99'], 'ships': {}}
    fields = ('frozen_m', 'straight_m', 'fleet_m', 'frozen_deg', 'yaw_rate_deg', 'fleet_deg',
              'static_m', 'conditional_helm_m', 'conditional_helm_deg')
    for (ship, group, dt), errors in sorted(scores.items()):
        stats = result['ships'].setdefault(str(ship), {}).setdefault(group, {})
        stats[str(dt)] = dict(n=len(errors), **{k: percentiles(v) for k, v in zip(fields, zip(*errors))})
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--swift-hull', type=int, action='append', default=[])
    args = parser.parse_args()
    output = samples(args.samples, swift_hulls=args.swift_hull)
    args.out.parent.mkdir(exist_ok=True, parents=True)
    args.out.write_text(json.dumps(output, indent=2) + '\n', encoding='utf8')
    print(output['counts'])
    for ship, groups in output['ships'].items():
        for dt, row in groups['all'].items():
            print(ship, dt, row)
