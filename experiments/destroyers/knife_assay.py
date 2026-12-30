"""Offline sensitivity of two starboard triples. No live timing for the 75 kt kit.

Inputs are archived own states and *synthetic* contacts on open water. We do
not assume the observed traces include launcher positions or shot times.
The proof deliberately requires one common camera line for either first rack.
"""
import argparse
from dataclasses import dataclass, replace
from itertools import product
import json
from math import degrees, isfinite
from pathlib import Path

from .convergence import rack_yaw, axis_yaw
from .coverage import Band, Footprint, Lane, contact_time
from .crossing import MEASURED, _geometry
from .helm_archive import packets, reconstruct
from .helm_response import supported
from .intercept import straight_time
from .impact_bounds import tangent
from .motion import Contact, KNOT, centre, difference, origin, unit
from .observations import observe, recordings
from .profiles import profile
from .scenarios import KLEBER, MARCEAU
from .strike import Budget, starboard, unwrap

LIBERTAD, SHIMAKAZE = 4284429648, 4282267344
CONTACTS = (
    ('large', LIBERTAD, 30., .95),
    ('fast', SHIMAKAZE, 41., .67),
    ('very_fast', KLEBER, 55.3, .79),
)
GAPS = (.30, .42, .51, .65, .80, 1., 1.2)
PARALLEL = (float('inf'),)
FOCUS = (1.12, 1.18)  # conditional range; the actual two yaw readings remain mandatory
BUDGET = Budget(trigger=.13, time_error=.025)


def assumed_timing(battery, more_error_s=0.):
    """Enclose two alternative assumptions, never register either as observed.

    A: preserve the measured *times*. B: preserve travel *distance* after
    subtracting pivot and inter-tube delays. Add any extra uncertainty on top.
    These hypotheses are a stress test, not bounds on an unmeasured projectile.
    """
    source = profile(MARCEAU).tubes
    ref = MEASURED[source.ammo_id]
    if (not isfinite(more_error_s) or more_error_s < 0 or not battery
            or not isfinite(battery.speed_kn) or battery.speed_kn <= 0
            or not battery.mounts or any(m.barrels != len(ref.effective_delays)
               or m.interval_s != source.mounts[0].interval_s for m in battery.mounts)):
        raise ValueError('incompatible sensitivity inputs')
    centre_times = []
    distance_error = 0.
    for i, delay in enumerate(ref.effective_delays):
        rail = ref.pivot_s + i * source.mounts[0].interval_s
        other = rail + (delay-rail) * source.speed_kn / battery.speed_kn
        centre_times.append(.5*(delay+other))
        distance_error = max(distance_error, abs(delay-other)*.5)
    return replace(ref, effective_delays=tuple(centre_times),
                   residual_s=ref.residual_s+distance_error+more_error_s)


@dataclass(frozen=True)
class Pair:
    a: float
    b: float
    gap: float
    reserve: float
    rack_rate: float


@dataclass(frozen=True)
class Aim:
    band: Band
    heading: float


def axis_interval(ship, course, target, issue, timing, focus):
    # First constrain each rack in world coordinates. Only camera axes
    # available to both racks at BOTH range endpoints are candidates. For a
    # fixed ray the transverse projection in axis_yaw is monotone in 1/range.
    if not focus:
        raise ValueError('missing focus envelope')
    linear = tangent(target, course, issue, ship.tubes, timing, BUDGET)
    if linear is None:
        return None
    target, timing = linear
    allowed = None
    for rack in starboard(ship):
        world = _geometry(ship, (rack,), course, target, issue, BUDGET, timing, time_vertices=True)
        if world is None:
            return None
        base = rack.offset.rotated(world.heading)
        for radius in focus:
            axis = Band(axis_yaw(base, world.band.low, radius),
                        axis_yaw(base, world.band.high, radius))
            allowed = axis if allowed is None else allowed.intersect(axis)
            if allowed is None:
                return None
    return Aim(allowed, world.heading)


def feasible_pair(ship, course, target, timing, gaps=GAPS, focus=FOCUS):
    """Pre-aligned, unobstructed hypothesis. No state/lock/input certification."""
    racks = starboard(ship)
    first = axis_interval(ship, course, target, 0., timing, focus)
    if first is None:
        return None
    for gap in gaps:
        # Don't count on a second action before the latest modelled receipt.
        if gap < timing.pivot_s + timing.lag_radius_s + 1/60 or gap > BUDGET.max_gap:
            continue
        second = axis_interval(ship, course, target, gap, timing, focus)
        if second is None:
            continue
        change = difference(second.heading, first.heading)
        reference = first.band.aim
        second_band = unwrap(second.band, reference)
        # Relative mount yaw and absolute camera yaw both have travel limits.
        # The ray rotates faster than its axis by at most R/(R-|offset|).
        # A change of focus also rotates it even if the axis is fixed.
        # Bound both effects, and reserve both endpoints' angular errors.
        closest, farthest = min(focus), max(focus)
        travel = min((1-m.offset.norm()/closest) *
                     (m.dps*(gap-BUDGET.time_error)-2*BUDGET.yaw_error)
                     - degrees(m.offset.norm()*(1/closest-1/farthest)) for m in racks)
        camera = BUDGET.camera_dps*(gap-BUDGET.time_error)-2*BUDGET.yaw_error
        if min(travel, camera) <= 0:
            continue
        delta = Band(change-travel, change+travel).intersect(Band(-camera, camera))
        if not delta:
            continue
        # Largest independent, symmetric offsets at both commands which
        # still fit both bands and their allowed difference.
        reserve = min(first.band.reserve, second_band.reserve, delta.reserve/2,
                      (second_band.high-first.band.low-delta.low)/4,
                      (first.band.high+delta.high-second_band.low)/4)
        if reserve <= 1.e-7:
            continue
        narrow = reserve - 1.e-8
        first_safe = first.band.inset(narrow)
        second_safe = second_band.inset(narrow)
        turn_safe = delta.inset(2*narrow)
        possible_first = first_safe.intersect(Band(second_safe.low-turn_safe.high,
                                                   second_safe.high-turn_safe.low))
        if possible_first is None:
            continue
        a = possible_first.aim
        possible_second = second_safe.intersect(turn_safe.shift(a))
        if possible_second is None:
            continue
        b = possible_second.aim
        moves = []
        for rack, r1, r2 in product(racks, focus, focus):
            start = rack_yaw(rack.offset, difference(a, first.heading), r1)
            end = rack_yaw(rack.offset, difference(b, second.heading), r2)
            moves.append((rack.traverse(start, end), rack.dps))
        if any(turn+2*BUDGET.yaw_error > rate*(gap-BUDGET.time_error)+1.e-8 for turn,rate in moves):
            continue
        return Pair(a, b, gap, reserve, max(m for m, _ in moves)/gap)
    return None


def check_edges(ship, course, target, pair, timing, focus=FOCUS):
    """Independent slab check of both rack orders and extreme rays/timings."""
    count = 0
    for rack in starboard(ship):
        for when, aim in ((0., pair.a), (pair.gap, pair.b)):
            spread = rack.fans[0]*BUDGET.fan_factor+BUDGET.yaw_error
            for i, delay in enumerate(timing.effective_delays):
                for radius, signs in product(focus, product((-1, 1), repeat=4)):
                    lag_sign, time_sign, fan_sign, side_sign = signs
                    lag = lag_sign * timing.lag_radius_s
                    pivot = course.at(when+timing.pivot_s+lag)
                    angle = course.at(when+timing.pivot_s).heading_deg
                    yaw = rack_yaw(rack.offset.rotated(angle), aim, radius) + spread*fan_sign
                    lateral = timing.transverse_offsets_km[i] + side_sign*timing.lateral_error_km
                    start = origin(pivot, rack.offset) + unit(yaw+90.) * lateral
                    epoch = when + delay + lag + time_sign*timing.residual_s
                    lane = Lane(rack.key, i, start, epoch, yaw, ship.tubes.speed_kn*KNOT,
                                ship.tubes.arming_s, ship.tubes.range_km)
                    if contact_time(target, lane) is None:
                        return False, count
                    count += 1
    return True, count


def reference_yaw(course, target, rack, delay, at, speed, pivot):
    launch = origin(course.at(at+pivot), rack.offset)
    offset = target.inner_at(at+delay)-launch
    time = straight_time(offset, target.body.velocity, speed*KNOT)
    if time is None:
        raise ValueError('no positive interception time')
    return (offset + target.body.velocity*time).bearing()


def encounter(own, kind, opposite, ahead):
    _, parameter, speed, beam = kind
    h = own.heading_deg
    heading = (h+180.) % 360 if opposite else h
    position = centre(own) + unit(h+90.)*beam + unit(h)*ahead
    target = Contact(1, position, unit(heading)*(speed*KNOT))
    return Footprint.centreline(parameter, target, heading)


def scenes(ship, course, step=.02, stress=(0., .02, .08), *, focus=FOCUS, time_only=False):
    if not .005 <= step <= .1:
        raise ValueError('invalid scan pitch')
    own = course.at(0.)
    result = {}
    for kind, opposite in product(CONTACTS, (True, False)):
        name = kind[0] + ('_head_on' if opposite else '_pursuit')
        closing = own.speed_knots + (1 if opposite else -1)*kind[2]
        if closing <= 0.:
            result[name] = dict(status='not_closing', closing_kn=closing)
            continue
        rows = {}
        for add in stress:
            timing = assumed_timing(ship.tubes, add)
            if time_only:
                timing = replace(MEASURED[profile(MARCEAU).tubes.ammo_id], residual_s=.04+add)
            possible = []
            for j in range(round(-1.5/step), round(1.8/step)+1):
                ahead = j*step
                if opposite and ahead <= 0:continue
                target = encounter(own, kind, opposite, ahead)
                pair = feasible_pair(ship, course, target, timing, focus=focus)
                if pair:
                    possible.append((ahead, pair))
            if not possible:
                rows[str(add)] = dict(n=0)
                continue
            best, pair = max(possible, key=lambda row: row[1].reserve)
            target = encounter(own, kind, opposite, best)
            passed, n = check_edges(ship, course, target, pair, timing, focus=focus)
            if not passed:
                raise ValueError('independent footprint test failed')
            early = []
            rear = min(starboard(ship), key=lambda m:m.offset.north)
            for speed in (profile(MARCEAU).tubes.speed_kn, ship.tubes.speed_kn):
                early.append(reference_yaw(course, target, rear, timing.effective_delays[1],
                                           0., speed, timing.pivot_s))
            intervals = []
            for distance, _ in possible:
                if not intervals or distance-intervals[-1][1] > step*1.01:
                    intervals.append([distance, distance])
                else:
                    intervals[-1][1] = distance
            rows[str(add)] = dict(n=len(possible), windows_m=[[round(1000*d) for d in q] for q in intervals],
                    chosen_m=round(1000*best), reserve_deg=pair.reserve, gap_s=pair.gap,
                    rack_rate_dps=pair.rack_rate, angle_change_deg=difference(early[1],early[0]),
                    extreme_rays=n)
        result[name] = dict(status='scanned', closing_kn=closing, stress=rows)
    return result


def anchors(folder):
    """One fixed selection rule per old recording. No future speed or turn input."""
    for ship, key, models, data in recordings(folder, [KLEBER]):
        if ship != KLEBER or not supported(models[False][0]):
            continue
        model, limit, *_ = models[False]
        trace = []
        for event in packets(data['pose'], data['rudder'], model.parameters.rudder_rate_per_second, limit):
            trace.append(event)
            if not event.interval or event.interval.speed < 50:
                continue
            obs = observe(data, event.time, models)
            if not obs or not obs.boost or obs.controls.telegraph != 4:
                continue
            state = reconstruct(obs, trace, models[True][4])
            if not state or abs(state.motion.yaw_rate_deg_s) > .12 or abs(state.motion.rudder_fraction) > .01:
                continue
            if state.motion.speed_knots < 56.:
                continue
            yield key, event.index, state
            break


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    runs = {}
    for key, index, state in anchors(args.samples):
        course = state.predictions(2.1)
        runs[key] = dict(index=index, speed_kn=state.motion.speed_knots, torp_kn=state.ship.tubes.speed_kn,
                         scenes=scenes(state.ship, course),
                         parallel=scenes(state.ship, course, focus=PARALLEL, stress=(0.,)),
                         time_only=scenes(state.ship, course, stress=(0.,), time_only=True))
        print(key, index, round(state.motion.speed_knots, 3),
              {n: [entry['n'] for entry in v.get('stress', {}).values()] for n,v in runs[key]['scenes'].items()})
    if not runs:
        raise ValueError('no applicable observed start state')
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(dict(runs=runs, observed_launch=False, offline_only=True),
                                   indent=2, allow_nan=False)+'\n', encoding='utf8')


if __name__ == '__main__':
    main()
