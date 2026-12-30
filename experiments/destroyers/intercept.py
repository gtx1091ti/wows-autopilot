"""Projectile geometry. No UI, control ownership, or automatic fire authority."""
from dataclasses import dataclass
from functools import lru_cache
from math import ceil, copysign, cos, hypot, isfinite, radians, sin, sqrt

from .motion import KNOT, XY, origin


@dataclass(frozen=True)
class Intercept:
    start: XY
    end: XY
    angle: float
    distance: float
    flight: float
    delay: float


def straight_time(delta, velocity, speed):
    """Earliest strictly positive root of |delta + v*t| = speed*t."""
    a = velocity.dot(velocity) - speed * speed
    b = 2 * delta.dot(velocity)
    c = delta.dot(delta)
    if c < 1e-14:
        return None
    if abs(a) < 1e-14:
        return -c / b if b < 0 else None
    discriminant = b * b - 4 * a * c
    if discriminant < 0:
        return None
    q = -.5 * (b + copysign(sqrt(discriminant), b))
    return min((r for r in (q / a, c / q if q else 0.) if r > 0), default=None)


def _root(residual, maximum):
    """Monotone decreasing, bounded root. Return no solution if outside model."""
    if residual(0.) <= 0 or residual(maximum) > 1e-10:
        return None
    lo, hi = 0., maximum
    for _ in range(32):
        mid = (lo + hi) * .5
        if residual(mid) > 0:
            lo = mid
        else:
            hi = mid
    return hi


def he_time(battery, distance):
    """Piecewise interpolation, first km approximate. Do not extrapolate beyond range."""
    if not battery.flight_s or not 0 <= distance <= battery.range_km:
        raise ValueError('HE curve outside its domain')
    high = max(1, ceil(distance))
    a = battery.flight_s[high - 1] or 0.
    return a + (battery.flight_s[high] - a) * (distance - high + 1)


def _gun_distance(battery, delta, velocity):
    """Exact root per linear HE time segment. The range residual is monotone."""
    times, maximum = battery.flight_s, battery.range_km
    # On [i,i+1], D = |delta + v * (times[i] + slope * (D-i))|.
    # The speed bound checked in solve() ensures there is one nonnegative
    # root on the extended line. Follow its direction to the correct segment.
    i = min(int(delta.norm()), ceil(maximum) - 1)
    for _ in range(ceil(maximum)):
        if not 0 <= i < ceil(maximum):
            return None
        base = times[i] or 0.
        slope = times[i + 1] - base
        shift = base - i * slope
        x, n = delta.x + velocity.x * shift, delta.north + velocity.north * shift
        vx, vn = velocity.x * slope, velocity.north * slope
        k = 1 - vx * vx - vn * vn
        along = x * vx + n * vn
        d = (along + sqrt(along * along + k * (x * x + n * n))) / k
        if d < i - 1e-10:
            i -= 1
        elif d > i + 1 + 1e-10:
            i += 1
        else:
            return d if d <= maximum else None
    return None


def _curve_distance(battery, start, target, delay, initial, speed):
    """Safeguarded Newton solve for turning contacts. Bracket the rare hard case."""
    bottom, top = 0., battery.range_km
    omega = radians(target.turn_dps)
    x0 = target.point.x - start.x
    z0 = target.point.north - start.north
    ux, uz = target.velocity
    times = battery.flight_s
    d = min(top, initial)
    for _ in range(7):
        if times:
            high = max(1, ceil(d))
            base = times[high - 1] or 0.
            slope = times[high] - base
            t = delay + base + slope * (d - high + 1)
        else:
            slope = 1 / speed
            t = delay + d * slope
        # Analytic turn displacement and velocity reuse a single sin/cos pair.
        # sin²/(1+cos) avoids loss of precision at very small turn rates.
        s, c = sin(omega * t), cos(omega * t)
        q = s * s / (1 + c) if c > .5 else 1 - c
        x = x0 + (ux * s + uz * q) / omega
        z = z0 + (uz * s - ux * q) / omega
        length = hypot(x, z)
        gap = length - d
        if abs(gap) < 1e-10:
            return d
        if gap > 0:
            if d == battery.range_km:
                return None
            bottom = d
        else:
            top = d
        dot = x * (ux * c + uz * s) + z * (uz * c - ux * s)
        gain = 1 - slope * dot / max(1e-12, length)
        guess = d + gap / gain if gain > 1e-12 else bottom
        d = guess if bottom < guess < top else .5 * (bottom + top)

    def residual(distance):
        dt = he_time(battery, distance) if battery.flight_s else distance / speed
        return (target.at(delay + dt) - start).norm() - distance
    return _root(residual, battery.range_km)


@lru_cache(maxsize=16)
def _max_slope(times):
    return max(b - (a or 0) for a, b in zip(times, times[1:]))


def solve(battery, mount, state_at_release, target, delay):
    """Positions share one epoch. Origin advances to release exactly once.

    The target advances through *both* preparation and flight. The torpedo starts
    at the pivot and uses its own world speed, not the firing ship's velocity.
    """
    if not isfinite(delay) or delay < 0:
        raise ValueError('invalid release time')
    start = origin(state_at_release, mount.offset)
    delta = target.at(delay) - start
    if delta.norm() < 1e-7:
        return None
    if battery.flight_s:
        # The target cannot outrun the slowest supported part of the HE curve.
        if _max_slope(battery.flight_s) * target.velocity.norm() >= 1:
            return None
        if target.velocity.norm() == 0:
            d = delta.norm()
        elif target.turn_dps == 0:
            d = _gun_distance(battery, delta, target.velocity)
        else:
            d = _curve_distance(battery, start, target, delay, delta.norm(), None)
        if d is None or d > battery.range_km:
            return None
        t = he_time(battery, d)
    else:
        speed = battery.speed_kn * KNOT
        if not speed > 0:
            raise ValueError('nonpositive projectile speed')
        if target.turn_dps == 0:
            t = straight_time(delta, target.velocity, speed)
        else:
            if target.velocity.norm() >= speed:
                return None  # multiple roots possible, no unverified branch
            d = _curve_distance(battery, start, target, delay, delta.norm(), speed)
            t = None if d is None else d / speed
        if t is None or t * speed > battery.range_km + 1e-9:
            return None
    end = target.at(delay + t)
    offset = end - start
    if offset.norm() < 1e-7:
        return None
    return Intercept(start, end, offset.bearing(), offset.norm(), t, delay)
