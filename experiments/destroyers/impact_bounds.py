"""Enclose a constant-turn target during the possible impact times, offline."""
from dataclasses import replace
from math import radians

from .motion import Contact, KNOT, centre, unit


def tangent(target, course, issue, battery, timing, budget):
    """Return a linear reference and a *remaining* position error.

    In this study the shooter is in forward motion at <= 75 map knots.
    The target centre cannot outrun a torpedo. Its distance from a fixed
    point therefore grows more slowly than travelled range. Bound all
    material-point arrivals by enclosing both launch origins and all launch
    instants. No future poses are observations: all come from the models.
    """
    if not target.body.turn_dps:
        return target, timing
    speed = battery.speed_kn*KNOT
    v = target.body.velocity.norm()
    rate = abs(radians(target.body.turn_dps))
    if v + target.radius*rate >= speed:
        return None
    lag = max(timing.lag_radius_s, budget.time_error)
    epoch = issue + timing.pivot_s
    if issue < 0 or epoch + lag + .4 > course.times[-1]:
        return None
    for dt in (0., -lag, lag, .4, .4-lag, .4+lag):
        pose = course.at(epoch+dt)
        rel = target.at(epoch+dt)-centre(pose)
        if (abs(pose.speed_knots) > 75. or rel.norm() > 2. or
                rel.dot(unit(pose.heading_deg+90.)) <= 0):
            return None
    base = centre(course.at(epoch))
    # Bound the tube displacement by its entire deck offset, movement
    # over the pivot interval, and the full transverse/position budgets.
    radius = (target.radius + max(m.offset.norm() for m in battery.mounts)
              + 75.*KNOT*lag + max(map(abs, timing.transverse_offsets_km))
              + timing.lateral_error_km + budget.position_error)
    half = lag + timing.residual_s
    first = issue + min(timing.effective_delays) - half
    last = issue + max(timing.effective_delays) + half
    mid = (first+last)*.5
    span = (last-first)*.5
    arm = battery.arming_s
    reach = battery.range_km / speed

    def distance(t):
        return (target.at(t)-base).norm()

    if (first < issue or not 0 < arm < reach or
            distance(mid+arm) - v*span <= speed*arm + radius or
            distance(mid+reach) + v*span + radius >= battery.range_km):
        return None

    def boundary(launch, offset, upper):
        a, b = launch+arm, launch+reach
        for _ in range(25):
            t = (a+b)*.5
            if distance(t) + offset > speed*(t-launch):
                a = t
            else:
                b = t
        return b if upper else a

    lo = boundary(first, -radius, False)
    hi = boundary(last, radius, True)
    pivot, dt = (lo+hi)*.5, (hi-lo)*.5
    # |acceleration|=v*rate and any point moves by at most arc length
    # under rotation about the centre. Apply both at the extremal dt.
    pad = rate*dt*(.5*v*dt + target.length + abs(target.axial))
    velocity = target.body.velocity.rotated(target.body.turn_dps*pivot)
    track = Contact(target.body.uid, target.at(pivot)-velocity*pivot, velocity)
    return (replace(target, body=track, heading=target.facing(pivot)),
            replace(timing, lateral_error_km=timing.lateral_error_km+pad))
