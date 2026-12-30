"""Co-registration of two deck positions and the convergence axis, for replay only."""
from math import asin, degrees, isfinite
from .motion import XY, difference, unit


def observed_axis(first, second):
    """Return (axis, range) in the supplied origin frame, for forward intersections."""
    (a, yaw_a), (b, yaw_b) = first, second
    if not all(map(isfinite, (*a, *b, yaw_a, yaw_b))):
        return None
    ua, ub = unit(yaw_a), unit(yaw_b)
    normal = XY(ub.north, -ub.x)
    dot = ua.dot(normal)
    if abs(dot) < 1.e-6:
        return None
    travel = (b-a).dot(normal)/dot
    crossing = a+ua*travel
    if travel <= 0 or (crossing-b).dot(ub) <= 0 or crossing.norm() < 1.e-6:
        return None
    return crossing.bearing(), crossing.norm()


def rack_yaw(offset, axis, focus):
    """The world direction from a pivot to a given point on the focus circle."""
    if not isfinite(axis) or not focus > offset.norm():
        raise ValueError('focus must enclose launcher')
    if focus == float('inf'):
        return axis
    direct = (unit(axis)*focus-offset).bearing()
    return axis+difference(direct, axis)


def axis_yaw(offset, world, focus):
    """Inverse on the same unwrapped turn. Strictly increasing outside the pivot."""
    if not isfinite(world) or not focus > offset.norm():
        raise ValueError('focus must enclose launcher')
    return world + degrees(asin(offset.dot(unit(world+90.))/focus))
