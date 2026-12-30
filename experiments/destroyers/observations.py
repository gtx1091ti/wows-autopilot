"""Causal adapters for private, anonymised own-ship motion arrays, with no game I/O."""
from dataclasses import dataclass, replace
import json
from math import atan2, degrees, hypot, radians
from pathlib import Path

import numpy as np

from wows_autopilot.control_rollout import Controls, MotionState
from wows_autopilot.fleet_motion import effective_config, fleet_model, resolve
from wows_autopilot.motion_dynamics import turn_drag_target
from .motion import Change, Course, XY, centre, difference, unit, KNOT
from .profiles import audited
from .effects import armed_profile, speed_branches

# Durations in replay seconds. A large gap cannot be scored by interpolating across it.
MAX_GAP = .45
HORIZONS = (.20, .30, .50, 1., 2.)


def before(events, epoch):
    return events[:np.searchsorted(events[:, 0], epoch, side='right')]


def value(events, epoch, default=0.):
    rows = before(events, epoch)
    return float(rows[-1, 1]) if len(rows) else default


def steering(commands, epoch, rate, max_angle):
    """Integrate only the actuator between acknowledged rudder-command changes."""
    actual = previous = target = 0.
    for t, raw in before(commands, epoch):
        cap = (t - previous) * rate
        actual += min(cap, max(-cap, target - actual))
        target = min(1., max(-1., raw / max_angle))
        previous = t
    cap = (epoch - previous) * rate
    return float(actual + min(cap, max(-cap, target - actual))), round(2 * target)


@dataclass(frozen=True)
class Observation:
    epoch: float
    motion: MotionState
    controls: Controls
    boost: bool
    cap: float
    model: object
    static_model: object
    ship: object
    speed_source: str

    def static(self):
        p = self.static_model.parameters.propulsion
        now = self.model.parameters.propulsion
        field = 'power_forward' if self.motion.engine_power >= 0 else 'power_reverse'
        power = self.motion.engine_power * getattr(p, field) / getattr(now, field)
        return replace(self, model=self.static_model,
                       motion=replace(self.motion, engine_power=power))

    def predictions(self, duration=2.):
        return Course(self.model, self.motion, self.controls, duration)

    def straight(self, dt):
        state = self.motion
        return centre(state) + unit(state.heading_deg - state.course_slip_deg) * (
            state.speed_knots * KNOT * dt)


def observe(sample, epoch, models):
    """Use only rows already available at the observation epoch.

    Speed, rudder and boost are event channels (the last value persists). Signed
    thrust is not the telegraph. Use its direction as a disclosed short-horizon
    propulsion hypothesis, never read the next event to infer the current gear.
    """
    pose = before(sample['pose'], epoch)[-4:]
    if len(pose) < 4 or pose[-1, 0] != epoch or max(np.diff(pose[:, 0])) > MAX_GAP:
        return None
    t, x, z, yaw = pose.T
    if t[-1] - t[0] < .16:
        return None
    dx, dz = x[-1] - x[-2], z[-1] - z[-2]
    if hypot(dx, dz) < .0001:
        return None
    # Extracted replicated speed is unsigned and quantized. Position gives sign.
    speed = value(sample['speed'], epoch) / 5.22
    heading = degrees(yaw[-1])
    drift = difference(heading, degrees(atan2(dx, dz)))
    if speed < 3 or abs(drift) > 60:
        return None  # audit forward-underway states only, count excluded rows
    yaw_rate = difference(heading, degrees(yaw[0])) / (t[-1] - t[0])
    boost = bool(value(sample['boost'], epoch))
    base, angle, config, cache, hidden, ship = models[boost]
    model = base
    source = "equipment"
    cap = base.parameters.propulsion.max_forward
    start = epoch - 1.
    # A speed ceiling is unknown on these historical tracks. Never anchor to an
    # expired boost, coasting overspeed, a falling speed, or future samples.
    if (speed > cap + .25 and value(sample['speed'], start) / 5.22 > cap + .25
            and value(sample['direction'], start) > 0 and value(sample['thrust'], start) >= 9
            and not any(len(before(sample[k], epoch)) > len(before(sample[k], start))
                        for k in ('boost', 'direction', 'thrust'))
            and abs(value(sample['speed'], start) / 5.22 - speed) <= 1.01 / 5.22):
        if hidden is not None:
            model = hidden
            source = 'consistent_with_skill'
        else:
            if speed not in cache:
                runtime = effective_config(config, (speed, None, boost))
                cache[speed], _ = fleet_model(runtime)
            model = cache[speed]
            source = 'measured_lower_bound'
    p, k = model.parameters, model.kinematics
    fraction, order = steering(sample['rudder'], epoch, p.rudder_rate_per_second, angle)
    sign = value(sample['direction'], epoch)
    gear = 4 if sign > 0 else (-1 if sign < 0 else 0)
    power = p.propulsion.power_forward if gear > 0 else -p.propulsion.power_reverse
    power *= min(1., max(0., value(sample['thrust'], epoch) / 10.)) if gear else 0.
    drag = turn_drag_target(abs(fraction), speed / p.propulsion.max_forward, k['turn_drag_exponent'],
                            k.get('regularized_turn_drag', 0.))
    state = MotionState(float(x[-1]), float(z[-1]), heading, speed, fraction,
                        float(yaw_rate), float(power), gear, course_slip_deg=drift,
                        turn_drag_fraction=drag)
    return Observation(float(epoch), state, Controls(gear, order), boost, cap, model, base, ship, source)


class Grade:
    """Future data is accessed only after prediction, for scoring and stratification."""
    def __init__(self, sample):
        self.sample = sample
        self.t, self.x, self.z, yaw = sample['pose'].T
        self.heading = np.degrees(np.unwrap(yaw))

    def valid(self, epoch, dt):
        end = epoch + dt
        i = np.searchsorted(self.t, epoch)
        j = np.searchsorted(self.t, end)
        return j < len(self.t) and not np.any(np.diff(self.t[i:j + 1]) > MAX_GAP)

    def at(self, time):
        return (XY(float(np.interp(time, self.t, self.x)),
                   float(np.interp(time, self.t, self.z))),
                float(np.interp(time, self.t, self.heading)))

    def recorded_helm(self, obs, dt, max_angle):
        """Counterfactual diagnostic with future rudder orders, never a predictor."""
        r = self.sample['rudder']
        future = before(r, obs.epoch + dt)[len(before(r, obs.epoch)):]
        if not len(future):
            return None
        changes = [Change(float(t - obs.epoch), rudder=round(2 * angle / max_angle))
                   for t, angle in future]
        return Course(obs.model, obs.motion, obs.controls, dt, changes)

    def changed(self, epoch, dt):
        return any(len(before(self.sample[k], epoch + dt)) > len(before(self.sample[k], epoch))
                   for k in ('rudder', 'boost', 'direction'))


def recordings(folder: Path, swift_hulls=()):
    data = audited()
    seen = set()
    for record in json.loads((folder / 'summary.json').read_bytes()):
        ship, digest = record['ship'], record['digest']
        if str(ship) not in data['ships'] or record['build'] != data['build']:
            continue
        if digest in seen or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
            raise ValueError('invalid or duplicate sample ID')
        seen.add(digest)
        models = {}
        for boost in (False, True):
            cfg = resolve(ship, record['modernizations'] + record['exteriors'],
                          units=record['units'], boost=boost)
            model, _ = fleet_model(cfg)
            skill = ship in swift_hulls
            choices = speed_branches(cfg, learned=skill, detected=None)
            hidden = fleet_model(choices['concealed'])[0] if 'concealed' in choices else None
            weapon = armed_profile(cfg, learned=skill)
            models[boost] = (model, radians(cfg.inputs().actuator['max_rudder_angle_deg']),
                             cfg, {}, hidden, weapon)
        with np.load(folder / (digest + '.npz'), allow_pickle=False) as file:
            sample = {k: file[k] for k in ('pose', 'rudder', 'speed', 'direction', 'thrust', 'boost')}
        for k, rows in sample.items():
            if (rows.ndim != 2 or rows.shape[1] != (4 if k == 'pose' else 2)
                    or not np.all(np.isfinite(rows)) or np.any(np.diff(rows[:, 0]) <= 0)):
                raise ValueError('invalid sample channel: ' + k)
        yield ship, digest[:10], models, sample
