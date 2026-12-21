"""Compare pursuit steering under matching recorded conditions, without input.

Replaying an unchanged command trace checks reproducibility only. For the two
counterfactuals, integrate the new commands. A differential run applies the
same recorded model residual to both paths as a sensitivity check. It is not
a new match or an independent estimate of the true alternative outcome.
"""
from dataclasses import replace
from math import atan2, degrees, hypot
import json
from pathlib import Path

from .coverage import Footprint
from .crossing import crossing_wave
from .motion import Course, KNOT, centre, difference, unit
from .pass_controller import body_frame, corridor
from .pursuit import KEY_INTERVAL, chase_helm
from .review import inputs
from .scenarios import open_sea
from .strike import Budget, starboard, wave
from .tracking import measured_case
from .training import OUT, read
from .training_input import TrainingSession
from wows_autopilot.control_rollout import Controls

ENVELOPE = Budget(trigger=.13, time_error=.025)
CASES = (('marceau-shimakaze-f', .67), ('marceau-libertad-g', .95))


def original(s, axis, right, seconds):
    """Training version from the two recorded passes, including its branch switch."""
    x, ahead = body_frame(s, axis)
    if ahead > .72:
        return corridor(s, axis, right)
    if seconds >= 25 and abs(x-right) <= .14:
        return 0
    along = s.target.body.velocity.dot(unit(axis))
    horizon = max(.5, abs(x)) / (s.ship.tubes.speed_kn * KNOT) + 1.
    lead = max(3., min(15., (ahead + along * horizon) /
                          max(.025, s.model.parameters.propulsion.max_forward * KNOT - along)))
    correction = degrees(atan2(x - right, max(.9, .1 * lead)))
    wish = axis + max(-22., min(22., correction))
    future = Course(s.model, s.self_state, Controls(4, 0), 2.6, step=.20).at(2.6)
    turn = difference(wish, future.heading_deg)
    return (1 if turn > 0 else -1) * (2 if abs(turn) > 7 else 1) if abs(turn) > 1.7 else 0


def revised(s, axis, right, seconds):
    return chase_helm(s, axis, right, narrow=measured_case(s, ENVELOPE))


def events(tag, archive):
    logs = inputs(tag)
    first = next(j for j, v in logs.items() if v['actions'])
    second = max(j for j, v in logs.items() if 'press' in v['actions'])
    session = TrainingSession(read(OUT / (tag + '.json')))
    with (archive / (tag + '.jsonl')).open('rb') as source:
        for line in source:
            r = json.loads(line)
            j = r['seq']
            if j > second + 90:
                break
            if j < first - 140 or j not in logs:
                continue
            s = session.read(r)
            if j == first:
                axis = s.target.heading
                t0 = r['time']
            if j >= first:
                yield r['time'] - t0, s, axis, logs[j]


def pose_change(observed, alternative, reference):
    """Pair the two simulated worlds at the same elapsed time."""
    return replace(observed,
                   x=observed.x + alternative.x - reference.x,
                   north=observed.north + alternative.north - reference.north,
                   heading_deg=(observed.heading_deg + difference(alternative.heading_deg,
                                                                  reference.heading_deg)) % 360,
                   speed_knots=observed.speed_knots + alternative.speed_knots - reference.speed_knots,
                   rudder_fraction=alternative.rudder_fraction,
                   yaw_rate_deg_s=observed.yaw_rate_deg_s + alternative.yaw_rate_deg_s - reference.yaw_rate_deg_s,
                   course_slip_deg=observed.course_slip_deg + alternative.course_slip_deg - reference.course_slip_deg)


def controls_advance(s, own, control, dt):
    return s.model.advance(own, control, dt)


def closed_loop(episode, policy, offset, *, corrected=False, lateral=0., heading=0., delay=.017):
    if not 0 <= delay < KEY_INTERVAL:
        raise ValueError('not a measured short-latency actuation')
    _, start, axis, _ = episode[0]
    reference = start.self_state
    side = unit(axis + 90.)
    trial = replace(reference, heading_deg=(reference.heading_deg + heading) % 360.,
                    x=reference.x + lateral * side.x, north=reference.north + lateral * side.north)
    helm = start.control.rudder
    last_press = -10.
    pending = None
    sent, track = [], []
    previous_t, prev = 0., start
    for t, s, _, _ in episode:
        if t > previous_t:
            reference = controls_advance(prev, reference, prev.control, t - previous_t)
            tick = previous_t
            if pending and t >= pending[0]:
                if pending[0] > tick:
                    trial = controls_advance(prev, trial, Controls(prev.control.telegraph, helm), pending[0] - tick)
                tick = pending[0]
                helm = pending[1]
                pending = None
            if t > tick:
                trial = controls_advance(prev, trial, Controls(prev.control.telegraph, helm), t - tick)
        measured = pose_change(s.self_state, trial, reference) if corrected else trial
        sample = replace(s, self_state=measured, control=Controls(s.control.telegraph, helm))
        # Honour measured initial acceleration, but end at the first real
        # stop command. No speculative steering after simulated release.
        if prev.control.telegraph == 4 and s.control.telegraph < 4:
            break
        if not pending and t - last_press >= KEY_INTERVAL:
            cmd = policy(sample, axis, offset, t)
            if cmd != helm:
                pending = t + delay, helm + (1 if cmd > helm else -1)
                last_press = t
                sent.append((t, pending[1]))
        track.append((t, sample, axis, pending is not None))
        previous_t, prev = t, s
    return sent, track


def projection_errors(episode, at=(3, 6, 9, 12, 18, 25, 32, 36)):
    first = episode[0][1]
    reference = first.self_state
    errors = []
    previous_t, prev = 0., first
    for t, s, _, log in episode:
        if 'press' in log['actions']:
            break
        if t > previous_t:
            reference = controls_advance(prev, reference, prev.control, t - previous_t)
        if len(errors) < len(at) and t >= at[len(errors)]:
            real = s.self_state
            errors.append(dict(t=round(t, 3),
                               distance_m=round(1000 * (centre(reference) - centre(real)).norm(), 2),
                               yaw_deg=round(difference(reference.heading_deg, real.heading_deg), 3),
                               speed_kn=round(reference.speed_knots - real.speed_knots, 3)))
        previous_t, prev = t, s
    return errors


def geometry(s, narrow, parallax=True):
    """Test a pair of ideal camera intervals, not observed lock or hit.

    Hold both launch-order hypotheses and actual equipment fixed. F's two
    calibrated offsets approximate the parallax of the aligned in-game view.
    Zero parallax is a diagnostic ablation, not an extra firing requirement.
    """
    course = Course(s.model, s.self_state, s.control, 2.1, step=.1)
    mounts = starboard(s.ship)
    scene = open_sea()
    if narrow:
        body = Footprint.centreline(s.row['poses'][str(s.row['opponent'])]['parameter'],
                                    s.target.body, s.target.heading)
        actual = {m.key: (-.56 if m.offset.north > -.03 else -2.02) for m in mounts}
        offsets = actual if parallax else {}
        a, b = (crossing_wave(s.ship, mounts, course, body, scene, dt, ENVELOPE, offsets)
                for dt in (0., .51))
        if not a or not b or abs(difference(a.band.aim, b.band.aim)) > min(m.dps for m in mounts) * .48:
            return False
    else:
        a, b = (wave(s.ship, mounts, course, s.target, scene, dt, ENVELOPE) for dt in (.13, .88))
        if (not a or not b or min(a.lookahead, b.lookahead) <= 0 or
                abs(difference(a.band.aim, b.band.aim)) > min(m.dps for m in mounts) * .3):
            return False
    return True


def score(sent, track, right):
    narrow = measured_case(track[0][1], ENVELOPE)
    station = .15 if narrow else .18
    gate = None
    shortest = float('inf')
    ready = None
    for t, s, axis, unsettled in track:
        x, n = body_frame(s, axis)
        shortest = min(shortest, hypot(x, n))
        state = s.self_state
        yaw = difference(state.heading_deg, axis)
        if state.speed_knots < .65 * s.model.parameters.propulsion.max_forward or abs(yaw) > 15:
            continue
        if gate is None and n <= station:
            gate = dict(t=round(t, 3), cross_m=round(1000 * x, 1), miss_m=round(abs(x-right)*1000, 1),
                        speed_kn=round(state.speed_knots, 2), yaw_deg=round(yaw, 3))
        if (ready is None and not unsettled and not s.control.rudder and
                abs(state.rudder_fraction) <= .09 and abs(state.yaw_rate_deg_s) <= 2.5 and
                -.35 < n <= (.15 if narrow else .18) and s.settled and geometry(s, narrow)):
            ready = round(t, 3)
    return dict(keys=len(sent), last_key_s=round(sent[-1][0], 3) if sent else None,
                closest_m=round(shortest*1000, 1), station=gate, ideal_pair_s=ready)


def compare(tag, offset, archive, sweep=False):
    episode = list(events(tag, archive))
    real = [(t, s, ax, False) for t, s, ax, d in episode if d['order']['phase'] != 'exit']
    pulses = [(t, None) for t, _, _, d in episode if {'e','q'}.intersection(a for a in d['actions'] if isinstance(a,str))]
    actual = score(pulses, real, offset)
    mismatches = sum(original(s, ax, offset, t) != d['order']['helm'] for t, s, ax, d in episode
                     if d['order']['phase'] != 'exit')
    runs = []
    variants = [(0., 0., .017)]
    if sweep:
        variants.extend((x, h, d) for x in (-.06, 0., .06) for h in (-3., 3.) for d in (.017, .055))
    for corrected in (False, True):
        for x, h, d in variants:
            row = dict(lateral=x, heading=h, delay=d, paired=corrected)
            for label, method in [('old', original), ('new', revised)]:
                sent, track = closed_loop(episode, method, offset, corrected=corrected, lateral=x, heading=h, delay=d)
                row[label] = score(sent, track, offset)
            runs.append(row)
    return dict(measured=actual, replay_errors=mismatches, replay_n=len(real),
                recorded_controls=projection_errors(episode), runs=runs)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, default=OUT / 'observer-raw')
    parser.add_argument('--sweep', action='store_true')
    parser.add_argument('--out', type=Path, default=OUT / 'helm.json')
    args = parser.parse_args()
    result = {}
    for label, offset in CASES:
        result[label] = item = compare(label, offset, args.archive, args.sweep)
        print(label, item['replay_errors'], item['measured'], item['runs'][:2])
    args.out.write_text(json.dumps(result, indent=2, allow_nan=False) + '\n', encoding='utf8')
