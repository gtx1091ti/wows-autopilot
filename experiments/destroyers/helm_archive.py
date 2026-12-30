"""Past-only state reconstruction on the extracted native 7 Hz DD tracks.

The archive contains thrust, not telegraph orders. Overspeed and propulsion
branches here are diagnostics for imperfect historical data. Never replace a
live speed panel, steering actuator or command receipt with this inference.
"""
from dataclasses import dataclass, replace
from functools import lru_cache
from math import atan2, degrees, hypot, isfinite

from .helm_response import HelmResponse, extra_drag
from .motion import KNOT, difference

TICK = 1 / 7


@dataclass(frozen=True)
class Step:
    speed: float
    yaw: float
    slip: float


def segment(a, b):
    """A single *movement* step. Wall timestamps jitter; gaps are unscored."""
    dt = b[0] - a[0]
    if not abs(dt - TICK) < .105:
        return None
    dx, dz = b[1]-a[1], b[2]-a[2]
    speed = hypot(dx, dz) / (KNOT*TICK)
    turn = difference(degrees(b[3]), degrees(a[3]))
    heading = degrees(a[3]) + .5*turn
    slip = difference(heading, degrees(atan2(dx, dz)))
    yaw = turn / TICK
    if not (.1 < speed < 75 and abs(slip) < 45 and abs(yaw) < 17):
        return None
    return Step(speed, yaw, slip)


def adjacent(a, b):
    return (a is not None and b is not None and abs(a.speed-b.speed) < 3.4
            and abs(a.yaw-b.yaw) < 4.5)


@dataclass(frozen=True)
class Packet:
    index: int
    time: float
    order: int
    helm: float
    interval: Step | None


def packets(pose, rudder, rate, max_angle):
    """The observed order applies to the interval ending at the same stamp.

    A later event is never snapped backwards, even when timestamps are close.
    After a gap the servo may be uncertain until reaching its next detent.
    """
    if not all(isfinite(n) and n > 0 for n in (rate, max_angle)):
        raise ValueError('invalid actuator')
    pos = order = 0
    fraction = 0.
    previous = None
    for i, row in enumerate(pose):
        stamp = float(row[0])
        if previous is not None and stamp <= previous[0]:
            raise ValueError('out of order positions')
        while pos < len(rudder) and rudder[pos][0] <= stamp:
            raw = float(rudder[pos][1]) / max_angle
            order = round(raw*2)
            if abs(order) > 2 or abs(raw*2-order) > .002:
                raise ValueError('non-detent helm')
            pos += 1
        step = segment(previous, row) if previous is not None else None
        travel = TICK * rate
        fraction += max(-travel, min(travel, order*.5 - fraction))
        yield Packet(i, stamp, order, fraction, step)
        previous = row


@lru_cache(maxsize=32)
def response(model):
    return HelmResponse(model)


def reconstruct(observation, history, concealed=None):
    """Infer starting pose, effective cap and power solely from the prefix."""
    if len(history) < 3:
        return None
    a, b, c = history[-3:]
    if (a.index+1 != b.index or b.index+1 != c.index or c.time != observation.epoch
            or c.order != observation.controls.rudder):
        raise ValueError('unmatched observation epoch or steering order')
    first, mid, last = a.interval, b.interval, c.interval
    if not adjacent(first, mid) or not adjacent(mid, last):
        return None
    v = 1.5*last.speed - .5*mid.speed
    w = 1.5*last.yaw - .5*mid.yaw
    drift = last.slip + .5*difference(last.slip, mid.slip)
    if not (.1 < v < 75 and abs(drift) < 45 and abs(w) < 20):
        return None
    model = observation.static_model
    p = model.parameters.propulsion
    if concealed is not None:
        for field in ('ship_parameter_id', 'build', 'equipment', 'hull', 'engine', 'boost', 'source_sha256'):
            if model.identity[field] != concealed.identity[field]:
                raise ValueError('incompatible alternate cap')
    # Net acceleration plus longitudinal drag estimates the already developed
    # thrust. The upper branch must be reachable by a learned skill.
    acc = (last.speed - first.speed)/(2*TICK)
    drag = p.power_forward * (mid.speed / p.max_forward)**2
    thrust = acc + drag*(1+extra_drag(mid.speed, b.helm, mid.slip, mid.yaw))
    gear = observation.controls.telegraph
    source = 'static'
    if gear == 4 and concealed is not None:
        high = concealed.parameters.propulsion
        if (thrust > .5*(p.power_forward + high.power_forward)
                or (v > p.max_forward + .25 and acc > -.105)):
            model, p, source = concealed, high, 'consistent_with_skill'
    cruise = False
    if gear == 4:
        level = thrust / p.power_forward
        cruise = v >= p.max_forward - .08 and level >= .7
        power = min(p.power_forward, max(0., thrust + p.power_forward*1.5*TICK/p.spool_forward))
        if level > .88:
            power = p.power_forward
        if v < p.boost_limit_forward:
            power = observation.motion.engine_power
    elif gear < 0:
        power = max(-p.power_reverse, min(0., thrust - p.power_reverse*1.5*TICK/p.spool_reverse))
    else:
        power = 0.
    motion = replace(observation.motion, speed_knots=v, rudder_fraction=c.helm,
                     course_slip_deg=drift, yaw_rate_deg_s=w, engine_power=power,
                     engine_cruising=cruise)
    return replace(observation, motion=motion, model=response(model), speed_source=source)
