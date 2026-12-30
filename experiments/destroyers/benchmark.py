"""Replay the firing platform, synthesize targets. Does NOT count live hits."""
import argparse
from collections import defaultdict
from dataclasses import replace
import json
from math import radians, sin
from pathlib import Path

from .audit import percentiles, samples
from .intercept import solve
from .preposition import Preposition
from .motion import Contact, KNOT, centre, difference, unit


def aim_error(estimated, actual):
    angle = abs(difference(estimated.angle, actual.angle))
    # Distance between points on the same flight-radius circle. Do not let a
    # phase error masquerade as a measured hit or penetrating damage.
    return angle, 2000 * actual.distance * sin(radians(angle / 2))


class ReleaseStudy:
    """One deterministic synthetic geometry per observed instant per range.

    Position forecasts know no future state. The target starts broadside of the
    *observed* ship. The truth branch replaces only the release hull pose.
    """
    def __init__(self):
        self.errors = defaultdict(list)
        self.sequence = defaultdict(int)
        self.preposition = Preposition()

    def __call__(self, ship, key, obs, pred, truth):
        vessel = obs.ship
        if vessel.role != 'knife_destroyer':
            return
        self.preposition.push(key, obs, pred)
        n = self.sequence[key]
        self.sequence[key] += 1
        battery = vessel.tubes
        own = obs.motion
        side = 1 if n % 2 else -1
        mounts = [m for m in battery.mounts if m.offset.x * side > 0]
        mount = mounts[(n // 2) % len(mounts)]
        direction = (n // (2 * len(mounts))) % 3 - 1
        velocity = unit(own.heading_deg) * (direction * 30 * KNOT)
        for radius in (.55, 1., 1.9):
            target = Contact(333, centre(own) + unit(own.heading_deg + side * 90) * radius, velocity)
            if radius == .55:
                self.preposition.compare(key, mount, target, truth)
            now = solve(battery, mount, own, target, 0.)
            # Turning only AFTER the last sample, deliberately unknown to the solver.
            bent = replace(target, turn_dps=side * 1.5)
            for dt in (.2, .3, .5, 1., 2.):
                hold = solve(battery, mount, own, target, dt)
                pos = obs.straight(dt)
                linear = solve(battery, mount, replace(own, x=pos.x, north=pos.north), target, dt)
                projected = solve(battery, mount, pred.at(dt), target, dt)
                if not truth.valid(obs.epoch, dt):
                    continue
                pos, heading = truth.at(obs.epoch + dt)
                actual = replace(own, x=pos.x, north=pos.north, heading_deg=heading)
                reference = solve(battery, mount, actual, target, dt)
                changed = solve(battery, mount, actual, bent, dt)
                if any(s is None for s in (now, hold, linear, projected, reference, changed)):
                    raise ValueError('unexpected unreachable shot in controlled geometry')
                rate = abs(difference(reference.angle - heading, now.angle - own.heading_deg)) / dt
                a, b = aim_error(hold, reference)
                _, c = aim_error(linear, reference)
                d, e = aim_error(projected, reference)
                _, f = aim_error(projected, changed)
                values = a, b, c, d, e, f, rate, float(rate > mount.dps)
                for group in ('all', {-1: 'opposing', 0: 'stationary', 1: 'parallel'}[direction]):
                    self.errors[ship, group, radius, dt].append(values)

    def summarize(self):
        result = {}
        fields = ('held_deg', 'held_m', 'linear_m', 'predicted_deg', 'predicted_m',
                  'unseen_turn_m', 'relative_rate_dps')
        for (ship, group, radius, dt), rows in sorted(self.errors.items()):
            item = result.setdefault(str(ship), {}).setdefault(group, {}).setdefault(str(radius), {})
            item[str(dt)] = dict(n=len(rows), over_traverse=sum(int(r[-1]) for r in rows),
                                 **{k: percentiles(v) for k, v in zip(fields, zip(*rows))})
        return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--swift-hull', type=int, action='append', default=[])
    args = parser.parse_args()
    study = ReleaseStudy()
    motion = samples(args.samples, study, swift_hulls=args.swift_hull)
    stats = study.summarize()
    if not stats:
        raise ValueError('no supported platform recordings for study')
    args.out.mkdir(exist_ok=True, parents=True)
    for name, result in [('motion', motion), ('release', stats),
                         ('preposition', study.preposition.summarize())]:
        (args.out / (name + '.json')).write_text(json.dumps(result, indent=2) + '\n', encoding='utf8')
    print(motion['counts'])
    for ship, groups in stats.items():
        for radius, ticks in groups['all'].items():
            row = ticks['0.3']
            print(ship, radius, {k: v[1] if isinstance(v, list) else v for k, v in row.items()})
