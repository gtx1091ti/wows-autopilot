"""Counterfactual approaches to a single non-evading contact in open water.

Replay states are only the starting boundary. Neither onboard observations
nor commands from the real ship after this point enter either alternative.
"""
import argparse
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, replace
import json
from pathlib import Path

from .clearance import Scene
from .convergence import rack_yaw
from .helm_response import HelmResponse
from .knife_assay import (BUDGET, CONTACTS, FOCUS, anchors, assumed_timing, axis_interval,
                          check_edges, encounter, feasible_pair)
from .motion import Change, Course, EffectChange, centre, difference, unit
from .profiles import audited, profile
from .strike import clear_run, starboard

EXIT = 13.
DT = .05


@dataclass(frozen=True)
class Slice:
    path: Course
    begin: float

    @property
    def times(self):
        return (0., self.path.times[-1]-self.begin)

    def at(self, delta):
        return self.path.at(self.begin+delta)


def approach(obs, start=1., hold=0., *, expiry=None):
    """All candidates see the same immediate loss of Swift in Silence.

    Start and hold are EFFECTIVE helm times. The real task would also need
    timely acknowledgement of the helm changes, switch, lock and alignment.
    """
    if (obs.controls.rudder or obs.controls.telegraph != 4 or not obs.boost or
            not 0 <= start <= start+hold < EXIT):
        raise ValueError('full-ahead boosted neutral entry required')
    commands = (Change(start, rudder=1), Change(start+hold, rudder=0)) if hold else ()
    motion = replace(obs.motion, boost_remaining_s=expiry)
    detected = HelmResponse(obs.static_model)
    return Course(obs.model, motion, obs.controls, EXIT, commands, step=DT,
                  effects=(EffectChange(0., detected),))


def prepared(ship, initial, target, pose, axis, when):
    """Can racks starting abeam and a camera on the contact turn by this time?"""
    free = when - BUDGET.switch - BUDGET.time_error
    look = (target.at(0.) - centre(initial)).bearing()
    if free <= 0 or abs(difference(axis, look)) > free*BUDGET.camera_dps:
        return False
    for rack in starboard(ship):
        for radius in FOCUS:
            angle = rack_yaw(rack.offset, difference(axis, pose.heading_deg), radius)
            if rack.traverse(90., angle) + BUDGET.yaw_error > rack.dps*free:
                return False
    return True


def ahead(path, target, t):
    own = path.at(t)
    return (target.at(t)-centre(own)).dot(unit(own.heading_deg))


def compare(ship, path, kind, *, error_s=0., course_change=0., turn=0., beam=None):
    """Only compare geometry and exposure to own hull contact, never press keys."""
    initial = path.at(0.)
    config = kind if beam is None else (*kind[:3], beam)
    target = encounter(initial, config, True, 2.10)
    body = replace(target.body, velocity=target.body.velocity.rotated(course_change), turn_dps=turn)
    target = replace(target, body=body, heading=target.heading+course_change)
    outer = audited()['waterlines'][str(ship.parameter)]['outer_m']*.001
    if not clear_run(path, target, outer, Scene((), ()), EXIT):
        return dict(status='unsafe_exit', pairs=0)
    clearance = min((target.at(t)-centre(p)).norm() - outer - target.radius
                    for t, p in zip(path.times, path.states))
    timing = assumed_timing(ship.tubes, error_s)
    maximum = path.models[0].parameters.propulsion.max_forward
    rows, counts = [], Counter()
    best = None
    for t, q, ctrl in zip(path.times, path.states, path.settings):
        if t + 2.1 > EXIT:
            break
        offset = (target.at(t)-centre(q)).rotated(-q.heading_deg)
        if not 0 < offset.north or offset.x <= 0 or offset.norm() > 2.:
            continue
        counts['in_range'] += 1
        # Preserve the measured pilot's maximum release yaw and actuator
        # fractions. No special permission to shoot while still swinging.
        if (abs(q.yaw_rate_deg_s) > 2.5 or abs(q.rudder_fraction) > .09 or
                ctrl.rudder or q.speed_knots < .65*maximum):
            counts['still_turning'] += 1
            continue
        course = Slice(path, t)
        contact = target.advance(t)
        pair = feasible_pair(ship, course, contact, timing)
        if pair is None:
            if axis_interval(ship, course, contact, 0., timing, FOCUS):
                counts['first_only'] += 1
            else:
                counts['no_common_axis'] += 1
            continue
        second = course.at(pair.gap)
        if (abs(second.yaw_rate_deg_s) > 2.5 or abs(second.rudder_fraction) > .09 or
                path.settings[bisect_right(path.times,t+pair.gap)-1].rudder):
            counts['second_unsettled'] += 1
            continue
        last = pair.gap+timing.pivot_s+timing.lag_radius_s+max(
            (m.barrels-1)*m.interval_s for m in starboard(ship))
        lead = ahead(course, contact, last)
        if lead <= 0:
            counts['late'] += 1
            continue
        if not prepared(ship, initial, target, course.at(timing.pivot_s), pair.a, t):
            counts['not_ready'] += 1
            continue
        rows.append(t)
        if best is None or pair.reserve > best[0].reserve+1.e-10:
            best = pair, course, contact, q, offset, lead
    stats = dict(status='scanned', pairs=len(rows), counts=dict(counts),
                 sampled_clearance_m=1000*clearance, windows=[])
    for t in rows:
        if stats['windows'] and t-stats['windows'][-1][-1] < DT*1.01:
            stats['windows'][-1][1] = t
        else:
            stats['windows'].append([t,t])
    if best:
        pair, course, contact, q, offset, lead = best
        good, n = check_edges(ship, course, contact, pair, timing)
        if not good:
            raise AssertionError('continuous interval failed independent corner replay')
        stats['best'] = dict(
            issue_s=course.begin, distance_m=offset.norm()*1000, across_m=offset.x*1000,
            forward_m=offset.north*1000, last_lead_m=lead*1000,
            heading_change_deg=difference(q.heading_deg, initial.heading_deg),
            speed_kn=q.speed_knots, yaw_dps=q.yaw_rate_deg_s, helm=q.rudder_fraction,
            gap_s=pair.gap, axis_margin_deg=pair.reserve, demand_dps=pair.rack_rate, checked_rays=n)
    return stats


def experiment(obs):
    ship = obs.ship
    direct = approach(obs)
    early = approach(obs, hold=2.8)
    late = approach(obs, start=3., hold=2.8)
    result = {}
    for kind in CONTACTS:
        result[kind[0]] = dict(direct=compare(ship,direct,kind), early=compare(ship,early,kind),
                               late=compare(ship,late,kind))
    focus = CONTACTS[-1]
    bare = profile(ship.parameter)
    # Isolate the published base traverse rate without changing any other input.
    rate = min(m.dps for m in starboard(bare))
    stock = replace(ship, tubes=replace(ship.tubes, mounts=tuple(
        replace(m,dps=rate) for m in ship.tubes.mounts)))
    result['stress'] = dict(
        timing={str(d):compare(ship,early,focus,error_s=d) for d in (.02,.04,.08)},
        angle={str(h):compare(ship,early,focus,course_change=h) for h in (-10.,-5.,5.,10.,20.)},
        turn={str(r):compare(ship,early,focus,turn=r) for r in (-.5,.5)},
        helm_jitter={str(dt):compare(ship,approach(obs,hold=2.8+dt),focus) for dt in (-.16,.16)},
        held={str(t):compare(ship,approach(obs,hold=t),focus) for t in (1.2,2.,2.4,3.2,3.6,4.)},
        stock_rate=compare(stock,early,focus), expiry=compare(ship,approach(obs,hold=2.8,expiry=2.),focus))
    return result


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--samples', type=Path, required=True)
    cli.add_argument('--out', type=Path, required=True)
    args = cli.parse_args()
    records = {}
    for key, i, state in anchors(args.samples):
        result = experiment(state)
        records[key] = dict(index=i, initial_kn=state.motion.speed_knots, cases=result)
        print(key,{k:[v[p]['pairs'] for p in ('direct','early','late')]
                   for k,v in result.items() if k!='stress'},flush=True)
    if not records:
        raise ValueError('no valid starting states')
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(dict(records=records, sample_s=DT, launch_measured=False,
                                        synthetic_contact=True),indent=2,allow_nan=False)+'\n',encoding='utf8')
