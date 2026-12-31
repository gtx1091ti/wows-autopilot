"""Time-aligned own paths and water contacts for destroyer fire control. km, seconds, true north."""
from bisect import bisect_right
from dataclasses import dataclass, replace
from math import atan2, cos, degrees, hypot, isfinite, radians, sin, sqrt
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


def intercept(relative, velocity, speed, reach=0.):
    """Earliest time to reach a translating circle. Zero radius is the point solution."""
    a=speed*speed-velocity.dot(velocity)
    b=relative.dot(velocity)-speed*reach
    c=relative.dot(relative)-reach*reach
    if c<1.e-12:
        return 0.
    discriminant=b*b+a*c
    if speed<=0 or discriminant<0:
        return None
    # c/(sqrt(D)-b) avoids loss of significance for a fast incoming target.
    divisor=sqrt(discriminant)-b
    return c/divisor if divisor>1.e-10 else None


def contact_ray(target, source, at, speed, along=0., across=0.):
    """Continue the observed motion and re-linearize a turn at arrival."""
    offset=unit(target.heading)*along + unit(target.heading+90.)*across
    delta=target.at(at)+offset.rotated(target.turn*at)-source
    t=intercept(delta, target.velocity.rotated(target.turn*at), speed)
    if t is None:
        return None
    if abs(target.turn)>.01:
        for _ in range(3):
            epoch=at+t
            delta=target.at(epoch)+offset.rotated(target.turn*epoch)-source
            v=target.velocity.rotated(target.turn*epoch)
            t=intercept(delta-v*t,v,speed)
            if t is None:
                return None
    p=target.at(at+t)+offset.rotated(target.turn*(at+t))-source
    return (p.bearing(),t) if p.norm()>.001 else None


RELEASE_DELAY=.78  # nominal middle torpedo in the existing fire solution


def nominal_ray(target,source,kit,water):
    """Match route scoring and fire control on lead, arming and the same shoreline."""
    ray=contact_ray(target,source,RELEASE_DELAY,kit.speed)
    if ray is None:
        return None,'no_intersection'
    _,t=ray
    if not kit.arm<t<kit.reach/kit.speed:
        return None,'outside_armed_reach'
    if not water.clear(source,target.at(RELEASE_DELAY+t),.055):
        return None,'blocked_terrain'
    return ray,None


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
    count=len(reference)
    if count not in (2,4) or len(mounts)!=count or not isfinite(map_yaw):
        return None
    if count==2 and any(m.side or abs(m.offset.x)>.001 for m in reference):
        return None

    def order(vectors):
        return sorted(vectors, key=lambda p: p.north)

    nominal = order([m.offset for m in reference])
    local = order([(p - pos).rotated(-map_yaw) for p in mounts])

    def axis(group):
        if count==2:return group[1]-group[0]
        return (group[3] + group[2] - group[1] - group[0]) * .5

    if (axis(local).norm() < .02 or axis(nominal).norm() < .02 or
            abs(axis(local).norm() - axis(nominal).norm()) > .003):
        return None
    correction = difference(axis(local).bearing(), axis(nominal).bearing())
    if not abs(correction) < 12.:
        return None
    aligned = [p.rotated(-correction) for p in local]
    if count==2:
        if any((a-b).norm()>=.004 for a,b in zip(nominal,aligned)):return None
        return (map_yaw+correction)%360.
    for i in (0, 2):
        pair = sorted(aligned[i:i+2])
        if not pair[0].x < -.002 < .002 < pair[1].x:
            return None
        for expected, seen in zip(sorted(nominal[i:i+2]), pair):
            if not (expected - seen).norm() < .004:
                return None
    return (map_yaw + correction) % 360.
