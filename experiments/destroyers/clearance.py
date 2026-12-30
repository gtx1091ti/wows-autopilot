"""Explicit synthetic corridors. These do not replace the live terrain-field gate."""
from dataclasses import dataclass
from math import isfinite, radians, sin

from .motion import Contact, KNOT, XY, unit


def closest(relative, velocity, duration):
    """Exact minimum separation of two linear tracks over [0,duration]."""
    speed2 = velocity.dot(velocity)
    cpa = max(0., min(duration, -relative.dot(velocity) / speed2)) if speed2 > 0 else 0.
    return (relative + velocity * cpa).norm()


@dataclass(frozen=True)
class Disk:
    point: XY
    radius: float

    def __post_init__(self):
        if not all(map(isfinite, (*self.point, self.radius))) or self.radius <= 0:
            raise ValueError('invalid footprint')


@dataclass(frozen=True)
class Ally:
    track: Contact
    radius: float

    def __post_init__(self):
        if not isfinite(self.radius) or self.radius <= 0:
            raise ValueError('invalid ally envelope')


def corridor_distance(initial, velocity, duration, radius, widening_rate):
    """Signed separation lower bound for a *continuous* widening straight corridor.

    For each instant the possible paths occupy a disk around the centre ray. The
    minimum of |p + v t| - r - w t occurs at an endpoint or where the derivative
    vanishes. Tangency is unsafe. Avoids sampling through fast crossings.
    """
    speed = velocity.norm()
    def gap(t):
        return (initial + velocity * t).norm() - radius - widening_rate * t
    if speed <= widening_rate:
        return gap(duration)
    along = initial.dot(velocity) / speed
    across = abs(initial.x * velocity.north - initial.north * velocity.x) / speed
    x = across * widening_rate / ((speed - widening_rate) * (speed + widening_rate)) ** .5
    t = min(duration, max(0., (x - along) / speed))
    return gap(t)


@dataclass(frozen=True)
class Scene:
    """An explicitly observed horizon, in seconds after this decision epoch.

    The exercise ship cannot claim HE visibility from a flat torpedo water ray.
    Pass a separate shell test. None means missing information, not open water.
    """
    terrain: tuple[Disk, ...] | None
    allies: tuple[Ally, ...] | None
    shell_test: object = None

    def obstruction(self, battery, mount, shot, target, target_radius):
        if battery.flight_s:
            if self.shell_test is None:
                return 'unknown_shell_path'
            return None if self.shell_test(battery, mount, shot) is True else 'shell_path'
        if self.terrain is None or self.allies is None:
            return 'unknown_water'
        speed = battery.speed_kn * KNOT
        if not isfinite(target_radius) or target_radius <= 0:
            return 'unknown_target_extent'
        if not mount.fans or not 0 < mount.fans[0] < 90:
            return 'unknown_spread'
        # Treat the narrow documented value as an outer half-angle here.
        # Calibration of the actual client convention is a separate prerequisite.
        spread = 2 * speed * sin(radians(mount.fans[0]) / 2)
        v = unit(shot.angle) * speed
        # Bound target curvature up to arming by the acceleration remainder.
        limit = battery.arming_s
        turn_error = .5 * abs(radians(target.turn_dps)) * target.velocity.norm() * limit**2
        if corridor_distance(shot.start - target.at(shot.delay),
                             v - target.velocity.rotated(target.turn_dps * shot.delay),
                             limit, target_radius + turn_error, spread) <= 1e-9:
            return 'arming'
        for disk in self.terrain:
            if corridor_distance(shot.start - disk.point, v, shot.flight,
                                 disk.radius, spread) <= 1e-9:
                return 'island'
        for ally in self.allies:
            if ally.track.turn_dps:
                return 'unknown_ally_curve'
            # A miss can carry on past the target. Check the entire remaining run.
            offset = shot.start - ally.track.at(shot.delay)
            if corridor_distance(offset, v - ally.track.velocity, battery.range_km / speed,
                                 ally.radius, spread) <= 1e-9:
                return 'ally'
        return None
