"""Time-aligned own paths and water contacts for destroyer fire control. km, seconds, true north."""
from bisect import bisect_right
from dataclasses import dataclass, replace
from math import atan2, cos, degrees, hypot, isfinite, radians, sin
from typing import NamedTuple

from wows_autopilot.control_rollout import Controls, MotionState

KNOT = .0026854  # map km / simulated second / knot, same as the fleet integrator


def difference(a, b):
    """Signed shortest rotation, clockwise positive, from b to a."""
    return (a - b + 180) % 360 - 180


class XY(NamedTuple):
    x: float
    north: float

    def __add__(self, other):
        return XY(self.x + other.x, self.north + other.north)

    def __sub__(self, other):
        return XY(self.x - other.x, self.north - other.north)

    def __mul__(self, factor):
        return XY(self.x * factor, self.north * factor)

    def dot(self, other):
        return self.x * other.x + self.north * other.north

    def norm(self):
        return hypot(self.x, self.north)

    def bearing(self):
        if self.norm() < 1e-9:
            raise ValueError('bearing undefined at coincident points')
        return degrees(atan2(self.x, self.north)) % 360

    def rotated(self, angle):
        a = radians(angle)
        c, s = cos(a), sin(a)
        return XY(self.x * c + self.north * s, -self.x * s + self.north * c)


def unit(angle):
    return XY(0., 1.).rotated(angle)


def centre(state):
    return XY(state.x, state.north)


def origin(state, local_offset):
    return centre(state) + local_offset.rotated(state.heading_deg)


@dataclass(frozen=True)
class Contact:
    """Centre at the observation epoch. Course incorporates current sideslip."""
    uid: int
    point: XY
    velocity: XY
    turn_dps: float = 0.

    def __post_init__(self):
        if self.uid <= 0 or not all(map(isfinite, (*self.point, *self.velocity, self.turn_dps))):
            raise ValueError('invalid contact')

    def at(self, seconds):
        # Integrate constant world speed and constant yaw rate, continuous at zero.
        if self.turn_dps == 0:
            return XY(self.point.x + seconds * self.velocity.x,
                      self.point.north + seconds * self.velocity.north)
        angle = self.turn_dps * seconds / 2
        a = radians(angle)
        factor = sin(a) / a if abs(a) > 1e-7 else 1. - a * a / 6
        return self.point + self.velocity.rotated(angle) * (seconds * factor)


@dataclass(frozen=True)
class Change:
    """Effective (acknowledged or hypothetical) time. Axes can switch independently."""
    at: float
    telegraph: int | None = None
    rudder: int | None = None


@dataclass(frozen=True)
class EffectChange:
    """Known transition to a different effective configuration of the same hull."""
    at: float
    model: object


def _transition(state, previous, updated):
    for key in ('ship_parameter_id', 'hull', 'engine', 'equipment', 'build', 'source_sha256'):
        if previous.identity.get(key) != updated.identity.get(key):
            raise ValueError('hull or equipment changed during projection')
    if bool(previous.after_boost) != bool(updated.after_boost):
        raise ValueError('use boost_remaining_s for boost expiry, not a visibility event')
    if state.boost_remaining_s == 0 and previous.after_boost:
        previous, updated = previous.after_boost, updated.after_boost
    if state.engine_power is None:
        raise ValueError('unknown engine state')
    field = 'power_forward' if state.engine_power >= 0 else 'power_reverse'
    ratio = getattr(updated.parameters.propulsion, field) / getattr(previous.parameters.propulsion, field)
    # Preserve speed, turn inertia, active order and spool fraction across the boundary.
    return replace(state, engine_power=state.engine_power * ratio)


class Course:
    """Use the actual fleet equations, never move the ship to make an aim work.

    Querying a new time must not perturb other predictions. Integrate at a fixed
    step and at each command boundary. A fractional query branches from its
    previous knot, without inserting a new knot.
    """
    def __init__(self, model, initial: MotionState, controls: Controls, duration,
                 changes=(), step=.05, *, effects=()):
        if (not 0 < step <= 1 or not 0 < duration < float('inf')
                or not all(map(isfinite, (initial.x, initial.north, initial.speed_knots,
                                           initial.heading_deg, initial.yaw_rate_deg_s,
                                           initial.rudder_fraction)))):
            raise ValueError('invalid trajectory')
        events = {}
        for change in changes:
            if not 0 <= change.at <= duration:
                raise ValueError('command outside prediction')
            if change.telegraph is None and change.rudder is None:
                raise ValueError('empty change')
            event = events.setdefault(change.at, {})
            for axis in ('telegraph', 'rudder'):
                value = getattr(change, axis)
                if value is None:
                    continue
                if axis in event and event[axis] != value:
                    raise ValueError('conflicting changes on one axis')
                event[axis] = value
        transitions = {}
        for event in effects:
            if not 0 <= event.at <= duration or event.at in transitions:
                raise ValueError('invalid transition time')
            transitions[event.at] = event.model
        self.models = []
        self.times = sorted({0., duration, *events, *transitions,
                             *(i * step for i in range(1, int(duration / step) + 1)
                               if i * step < duration)})
        state = initial
        self.states = []
        self.settings = []
        previous = 0.
        for time in self.times:
            if time - previous > 1e-10:
                state = model.advance(state, controls, min(time - previous, 1.))
            if time in transitions:
                state = _transition(state, model, transitions[time])
                model = transitions[time]
            self.models.append(model)
            if time in events:
                controls = replace(controls, **events[time])
            self.states.append(state)
            self.settings.append(controls)
            previous = time

    def at(self, time):
        if not 0 <= time <= self.times[-1] + 1e-10:
            raise ValueError('time outside prediction')
        index = bisect_right(self.times, time) - 1
        dt = time - self.times[index]
        state = self.states[index]
        if dt <= 1e-10:
            return state
        return self.models[index].advance(state, self.settings[index], min(1., dt))


def rack_heading(reference, mounts, pos, map_yaw):
    """Recover heading from *stationary deck bases*, never launcher bearings."""
    if len(reference) != 4 or len(mounts) != 4 or not isfinite(map_yaw):
        return None

    def order(vectors):
        return sorted(vectors, key=lambda p: p.north)

    nominal = order([m.offset for m in reference])
    local = order([(p - pos).rotated(-map_yaw) for p in mounts])

    def axis(group):
        return (group[3] + group[2] - group[1] - group[0]) * .5

    if (axis(local).norm() < .02 or axis(nominal).norm() < .02 or
            abs(axis(local).norm() - axis(nominal).norm()) > .003):
        return None
    correction = difference(axis(local).bearing(), axis(nominal).bearing())
    if not abs(correction) < 12.:
        return None
    aligned = [p.rotated(-correction) for p in local]
    for i in (0, 2):
        pair = sorted(aligned[i:i+2])
        if not pair[0].x < -.002 < .002 < pair[1].x:
            return None
        for expected, seen in zip(sorted(nominal[i:i+2]), pair):
            if not (expected - seen).norm() < .004:
                return None
    return (map_yaw + correction) % 360.
