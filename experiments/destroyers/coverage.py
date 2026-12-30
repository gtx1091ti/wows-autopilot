"""Sufficient yaw intervals for a whole fan intersecting a moving footprint.

Coordinates are in game map km. This proves geometrical coverage under the
stated hypotheses only. No claim about server collision, damage or input timing.
"""
from dataclasses import dataclass
from math import atan2, degrees, hypot, isfinite, radians
from .intercept import straight_time
from .motion import Contact, XY, difference, unit
from .profiles import audited


@dataclass(frozen=True, slots=True)
class Footprint:
    body: Contact
    heading: float
    length: float    # inner half-length
    width: float     # inner half-beam
    radius: float    # outer radius, for arming, clearance and reach
    axial: float = 0.  # midpoint of the inscribed segment, measured forward from the hull pivot

    def __post_init__(self):
        if not all(map(isfinite, (self.length, self.width, self.radius, self.heading, self.axial))):
            raise ValueError('invalid footprint')
        if self.width <= 0 or self.length <= 0 or hypot(self.length + abs(self.axial), self.width) > self.radius:
            raise ValueError('bad footprint bounds')

    @classmethod
    def measured(cls, parameter, body, heading):
        row = audited()['waterlines'][str(parameter)]
        return cls(body, heading, row['half_length_m'] / 1000, row['half_beam_m'] / 1000,
                   row['outer_m'] / 1000)

    @classmethod
    def centreline(cls, parameter, body, heading):
        row = audited()['waterlines'][str(parameter)]
        fore, aft = row['fore_m'] / 1000, row['aft_m'] / 1000
        return cls(body, heading, (fore + aft) / 2, row['spine_beam_m'] / 1000,
                   row['outer_m'] / 1000, (fore - aft) / 2)

    def inner_at(self, t):
        return self.at(t) + unit(self.facing(t)) * self.axial

    def inner_contact(self):
        # The off-centre aim point has a tangential velocity in a turn.
        extra = unit(self.heading + 90.) * (radians(self.body.turn_dps) * self.axial)
        return Contact(self.body.uid, self.inner_at(0.), self.body.velocity + extra,
                       self.body.turn_dps)

    def facing(self, t):
        return self.heading + t * self.body.turn_dps

    def at(self, t):
        return self.body.at(t)

    def advance(self, dt):
        c = self.body
        return Footprint(Contact(c.uid, c.at(dt), c.velocity.rotated(c.turn_dps * dt), c.turn_dps),
                         self.facing(dt), self.length, self.width, self.radius, self.axial)


@dataclass(frozen=True, slots=True)
class Band:
    low: float
    high: float

    @property
    def aim(self):
        return (self.low + self.high) * .5

    @property
    def reserve(self):
        return (self.high - self.low) * .5

    def intersect(self, other):
        if other is None:
            return None
        lo = max(self.low, other.low)
        hi = min(self.high, other.high)
        return Band(lo, hi) if lo <= hi else None

    def shift(self, d):
        return Band(self.low + d, self.high + d)

    def inset(self, d):
        return Band(self.low + d, self.high - d) if self.reserve >= d else None

    def nearest(self, angle):
        return min(self.high, max(self.low, angle))

    def contains(self, angle):
        return self.low <= angle <= self.high


def _curved_corner(body, offset, start, t, speed, limit):
    """Unique arrival for a rigid point on a rotating, translating hull."""
    lo, hi = 0., limit
    for _ in range(32):
        flight = (lo + hi) / 2
        point = body.at(t + flight) + offset.rotated(body.turn_dps * flight) - start
        if point.norm() > speed * flight:
            lo = flight
        else:
            hi = flight
    return body.at(t + hi) + offset.rotated(body.turn_dps * hi) - start


def fan_interval(target, start, t, speed, arming, reach, *, erosion=0.):
    """World bearings that pass through the target at their respective arrival.

    For any material point P of the inner rectangle, |P(t+u)-start|-speed*u
    decreases strictly when every point moves slower than the projectile. The
    outer radius proves all roots are armed and within range. The angle at the
    unique root varies continuously along a segment joining two corners.
    It cannot pass through the direction opposite the initial centre because
    the projectile outruns the target. Thus *every* intermediate bearing in
    this unwrapped interval hits, even when the rectangle rotates. Four corners
    give a sufficient inner interval, not a loose bounding-box maximum.
    """
    if (not all(map(isfinite, (t, speed, arming, reach, erosion, *start)))
            or t < 0 or speed <= 0 or not 0 < arming < reach / speed or erosion < 0):
        raise ValueError('invalid fan inputs')
    if erosion >= min(target.length, target.width):
        return None
    c, v = target.body, target.body.velocity
    limit = reach / speed
    if v.norm() + abs(radians(c.turn_dps)) * target.radius >= speed:
        return None
    if ((target.at(t + arming) - start).norm() <= target.radius + speed * arming + erosion
            or (target.at(t + limit) - start).norm() + target.radius + erosion >= reach):
        return None
    delta = target.at(t) - start
    anchor = delta.bearing()
    front = unit(target.facing(t)) * (target.length - erosion)
    right = unit(target.facing(t) + 90.) * (target.width - erosion)
    rays = []
    for point in (front + right, front - right, right - front, (front + right) * -1.):
        point = point + unit(target.facing(t)) * target.axial
        if c.turn_dps:
            vec = _curved_corner(c, point, start, t, speed, limit)
        else:
            off = delta + point
            flight = straight_time(off, v, speed)
            if flight is None or not arming <= flight <= limit:
                return None
            vec = off + v * flight
        rays.append(anchor + difference(degrees(atan2(vec.x, vec.north)), anchor))
    return Band(min(rays), max(rays))


@dataclass(frozen=True, slots=True)
class Lane:
    mount: str
    index: int
    start: XY
    release: float
    yaw: float
    speed: float
    arming: float
    reach: float

    def at(self, t):
        return self.start + unit(self.yaw) * (self.speed * (t - self.release))


def contact_time(target, lane):
    """Independent check of an individual ray. Return first armed contact or None.

    Exact slab intersection for constant heading. For turns, verify a point
    strictly inside a continuously moving rectangle before reporting a hit.
    This verifier may miss a grazing turn. Never credit a sampled near miss.
    """
    velocity = unit(lane.yaw) * lane.speed
    lo, hi = lane.arming, lane.reach / lane.speed
    if not target.body.turn_dps:
        p = (lane.start - target.inner_at(lane.release)).rotated(-target.heading)
        w = (velocity - target.body.velocity).rotated(-target.heading)
        for pos, rate, half in ((p.x, w.x, target.width), (p.north, w.north, target.length)):
            if abs(rate) < 1e-12:
                if abs(pos) > half:
                    return None
                continue
            a, b = (-half - pos) / rate, (half - pos) / rate
            lo, hi = max(lo, min(a, b)), min(hi, max(a, b))
            if lo > hi + 1e-10:
                return None
        return lane.release + lo
    # Bound the rate of closing to the moving and turning rectangle, and
    # advance conservatively. This is deliberately independent of fan_interval.
    bound = (lane.speed + target.body.velocity.norm()
             + abs(radians(target.body.turn_dps)) * target.radius)
    elapsed = lo
    for _ in range(500):
        if elapsed > hi:
            return None
        time = lane.release + elapsed
        pt = (lane.at(time) - target.inner_at(time)).rotated(-target.facing(time))
        gap = max(abs(pt.x) - target.width, abs(pt.north) - target.length)
        if gap <= 0:
            return time
        elapsed += max(1.e-5, gap / bound)
    return None
