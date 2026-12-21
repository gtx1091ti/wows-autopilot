"""Right-hand crossing intervals with launch timing measured in Ocean training.

Only for the observed projectile and narrow fan. Unknown kits retain the
uncalibrated, conservative path. This module has no input or client bindings.
"""
from dataclasses import dataclass
from math import asin, degrees, isfinite, radians

from .coverage import Band
from .motion import difference, origin, unit, centre, KNOT
from .strike import _arc, unwrap, Wave


@dataclass(frozen=True, slots=True)
class GroupTiming:
    # Times are relative to the issue observation, not server clocks.
    pivot_s: float
    effective_delays: tuple[float, ...]
    transverse_offsets_km: tuple[float, ...]
    residual_s: float
    lag_radius_s: float
    lateral_error_km: float


# D/E/F/G: .1335–.2655 s to the selected rack's reload receipt. Its
# position and clock move together. Visible rays extrapolate back another
# .44/.58/.875 s relative to that reference. Not server immersion times.
MEASURED = {
    4276503376: GroupTiming(.20, (.64, .78, 1.075), (.007, -.0005, -.008), .04, .08, .0025)
}


def _to_world(relative, velocity, speed):
    """Undo the change of reference from a relative ray to a water bearing."""
    normal = unit(relative + 90.)
    lateral = velocity.dot(normal)
    if abs(lateral) >= speed:
        raise ValueError('no unique translation')
    return relative + degrees(asin(lateral / speed))


def cross_segment(offset, velocity, heading, arm, reach, speed, length, uncertainty):
    """Sufficient world yaw interval for hitting a moving *interior* segment.

    In the target velocity frame a ray travels along w = s*u-v. Points on the
    fore and aft ends of an internal centreline segment must be on opposite
    sides of that ray by more than the given uncertainty radius. A continuous
    displacement bounded by that radius cannot remove the crossing, even for
    a narrow ship. Require the whole perturbed segment to lie forward of the
    ray's armed point and before the end of the run. No width inflation.
    """
    if (speed <= velocity.norm() or uncertainty < 0 or not 0 < arm < reach / speed
            or length <= 0 or offset.norm() <= length + uncertainty):
        return None
    forward = unit(heading)
    # The norm bounds also exclude a target that is already inside arming.
    if ((offset + velocity * arm).norm() <= speed * arm + length + uncertainty or
            (offset + velocity * (reach / speed)).norm() + length + uncertainty >= reach):
        return None
    centreline = offset.bearing()
    endpoints = []
    for end in (offset + forward * length, offset - forward * length):
        d = end.norm()
        if d <= uncertainty:
            return None
        a = centreline + difference(end.bearing(), centreline)
        endpoints.append((a, degrees(asin(uncertainty / d))))
    (lo, r), (hi, s) = sorted(endpoints)
    if hi - lo >= 180 or hi - lo <= r + s:
        return None
    a, b = _to_world(lo + r, velocity, speed), _to_world(hi - s, velocity, speed)
    if b <= a:
        return None
    return Band(a, b)


def crossing_wave(ship, mounts, course, target, scene, issue, budget, offsets=None):
    """Bound the complete fan for both ends of a correlated reload interval.

    Between those bounds use a linear chord for each pivot. For a fixed ray
    the moving segment's signed end distances in the velocity frame are
    affine in this shift. Opposite sides with positive margin at the corners
    suffice throughout. Use a disk for range, contact-time and turn bounds.
    """
    if not ship.tubes or not mounts:
        return None
    timing = MEASURED.get(ship.tubes.ammo_id)
    if not timing or abs(ship.tubes.speed_kn - 60.) > .01:
        return None
    return _geometry(ship, mounts, course, target, issue, budget, timing, offsets)


def _geometry(ship, mounts, course, target, issue, budget, timing, offsets=None, *, time_vertices=False):
    """Geometry alone; neither launcher readiness nor evidence of calibration."""
    from .strike import starboard
    from .intercept import straight_time
    offsets = offsets or {}
    if not mounts or not set(mounts).issubset(starboard(ship)):
        return None
    battery = ship.tubes
    lag = max(timing.lag_radius_s, budget.time_error)
    epoch = issue + timing.pivot_s
    if (not isfinite(issue) or issue < 0 or lag >= timing.pivot_s or
            epoch + lag + .4 > course.times[-1]):
        return None
    poses = tuple(course.at(epoch + dt) for dt in (-lag, 0., lag))
    st = poses[1]
    velocity = target.body.velocity
    speed = battery.speed_kn * KNOT
    if velocity.norm() >= speed:
        return None
    heading = st.heading_deg
    for dt in (-lag, 0., lag, .4 - lag, .4, .4 + lag):
        pose = course.at(epoch + dt)
        rel = target.at(epoch + dt) - centre(pose)
        if rel.norm() > 2. or rel.dot(unit(pose.heading_deg + 90)) <= 0:
            return None
    allowed = Band(heading, heading + 180)
    checks = []
    travel = battery.range_km / speed
    turn = abs(radians(target.body.turn_dps))
    outer = target.radius
    for mount in mounts:
        tubes = tuple(origin(p, mount.offset) for p in poses)
        tube = tubes[1]
        bias = offsets.get(mount.key, 0.)
        if not isfinite(bias):
            return None
        half = mount.fans[0] * budget.fan_factor + budget.yaw_error
        smear = max(abs(difference(p.heading_deg, heading)) for p in poses)
        allowed = allowed.intersect(_arc(mount).shift(heading - bias).inset(budget.yaw_error + smear))
        if allowed is None:
            return None
        # Chord deviations are carried into the uncertainty, including
        # the measured lateral position residual for each timing slot.
        bow = ((tubes[0] + tubes[2]) * .5 - tube).norm()
        fixed_error = (budget.position_error + timing.lateral_error_km + 2*bow
                       + (0. if time_vertices else velocity.norm() * timing.residual_s))
        for delay, shift in zip(timing.effective_delays, timing.transverse_offsets_km):
            t = issue + delay
            offset = target.inner_at(0.) + velocity * t - tube
            flight = straight_time(offset, velocity, speed)
            if not flight:
                return None
            base = (offset + velocity * flight).bearing()
            ref = heading + 90. + difference(base, heading + 90.)
            # Express lateral offset in the ray's frame. Restrict the
            # direction to this cone before bounding its rotation error.
            span = .20
            available = Band(ref-degrees(span), ref+degrees(span)).inset(half)
            if not available:
                return None
            allowed = allowed.intersect(available.shift(-bias))
            if not allowed:
                return None
            lateral = unit(ref + 90.) * shift
            offset = offset - lateral
            relative = tuple(velocity * dt - (q - tube)
                             for dt, q in ((-lag, tubes[0]), (lag, tubes[-1])))
            if time_vertices:
                # Independent timing variation lies along the target velocity.
                # Its Cartesian product with the pivot chord is a parallelogram.
                # Signed distances to the ray are affine over these four corners.
                shift_v = velocity*timing.residual_s
                relative = tuple(edge + side for edge in relative for side in (shift_v, shift_v * -1.))
            radius = outer + max(delta.norm() for delta in relative)
            # A single range guard for all possible intermediate lags.
            arm = battery.arming_s
            if ((offset + velocity * arm).norm() <= speed * arm + radius or
                    (offset + velocity * travel).norm() + radius >= battery.range_km):
                return None
            delta2 = speed * speed - velocity.dot(velocity)
            b = offset.dot(velocity) + speed * radius
            end = (b + (b*b + delta2 * (offset.dot(offset) - radius*radius))**.5) / delta2
            if not 0 < end <= travel:
                return None
            horizon = t + lag + timing.residual_s + end
            pad = (fixed_error + abs(shift) * span
                   + turn * horizon * (target.length + abs(target.axial) + velocity.norm() * horizon / 2))
            if target.length + pad >= outer:
                return None
            for delta in relative:
                part = cross_segment(offset + delta, velocity, target.heading, arm,
                                     battery.range_km, speed, target.length, pad)
                if part is None:
                    return None
                band = unwrap(part, heading + 90.).inset(half)
                allowed = allowed.intersect(band.shift(-bias)) if band else None
                if allowed is None:
                    return None
            checks.append((tube + lateral, t, bias, half, pad + radius - outer))
    last = target.at(epoch + .4) - centre(course.at(epoch + .4))
    aspect = abs(difference(allowed.aim, target.heading))
    return Wave(epoch, allowed, allowed.aim, tuple(checks), (target.at(epoch)-centre(st)).norm(),
                heading, last.dot(unit(course.at(epoch+.4).heading_deg)), min(aspect, 180 - aspect))
