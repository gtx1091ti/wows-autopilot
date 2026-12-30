"""High-speed starboard pass study. Neither an HE fallback nor a live firing API."""
from dataclasses import dataclass
from functools import lru_cache
from math import ceil, isfinite, radians

from .coverage import Band, Lane, fan_interval
from .motion import KNOT, centre, origin, difference, unit
from .clearance import corridor_distance


@dataclass(frozen=True)
class Budget:
    # Experimental envelopes, not measured DD timings.
    trigger: float = .08
    time_error: float = .02
    acknowledgement: float = .47
    switch: float = .30
    camera_dps: float = 180.
    yaw_error: float = .35
    position_error: float = .004
    fan_factor: float = .5  # 3.6 deg full fan; 1.0 for the wider stress case
    max_gap: float = 1.25
    step: float = .05

    def __post_init__(self):
        if (not all(isfinite(v) and v >= 0 for v in vars(self).values()) or
                self.time_error > self.trigger or self.step == 0 or self.camera_dps == 0
                or self.fan_factor < .5 or self.max_gap < self.acknowledgement):
            raise ValueError('invalid release envelope')


@dataclass(frozen=True)
class Wave:
    epoch: float
    band: Band
    yaw: float
    forecast: tuple
    distance: float
    heading: float
    lookahead: float
    aspect: float

    def at_yaw(self, yaw):
        if not self.band.contains(yaw):
            raise ValueError('outside the area of six-hit coverage')
        return Wave(self.epoch, self.band, yaw, self.forecast, self.distance, self.heading,
                    self.lookahead, self.aspect)


@dataclass(frozen=True)
class Pass:
    slot_at: float
    first: Wave
    second: Wave
    spare: float
    rate_dps: float


@lru_cache(maxsize=32)
def _arc(mount):
    limits = {0., 180.}
    for a, b in (mount.sector, *mount.dead):
        for x in (a, b):
            deg = (mount.base + x) % 360
            if 0 < deg < 180:
                limits.add(deg)
    points = sorted(limits)
    spans = [(a, b) for a, b in zip(points, points[1:]) if mount.can_fire((a + b) / 2)]
    if len(spans) != 1:
        raise ValueError('unverified starboard layout')
    lo, hi = spans[0]
    return Band(lo + 1e-6, hi - 1e-6)


def starboard(ship):
    if ship.role != 'knife_destroyer' or ship.tubes is None:
        raise ValueError('starboard run requires a bound assault kit')
    mounts = tuple(m for m in ship.tubes.mounts if m.offset.x > 0 and m.can_fire(90.))
    if (len(mounts) != 2 or any(m.barrels != 3 or m.interval_s <= 0 or not m.fans for m in mounts)
            or any(m not in mounts and m.can_fire(90.) for m in ship.tubes.mounts)):
        raise ValueError('expected exactly two confirmed triple launchers on starboard')
    return mounts


def unwrap(band, reference):
    return band.shift(reference + difference(band.aim, reference) - band.aim)


def clear_run(course, target, own_radius, scene, until):
    """Conservative full-hull separation for a supplied course and an exit leg.

    This is a guard for synthetic open water. A real chart still requires the
    caller's map binding, trajectory and threat vetoes.
    """
    if scene.terrain is None or scene.allies is None or until > course.times[-1]:
        return False
    last = 0.
    for t, pose in zip(course.times, course.states):
        if t > until + 1e-9:
            break
        if pose.speed_knots <= 0:
            return False
        own = centre(pose)
        sweep = (t - last) * (abs(pose.speed_knots) * KNOT + target.body.velocity.norm())
        if (target.at(t) - own).norm() <= own_radius + target.radius + sweep:
            return False
        for item in scene.terrain:
            if (item.point - own).norm() <= own_radius + item.radius + sweep:
                return False
        for ally in scene.allies:
            if ((ally.track.at(t) - own).norm() <= own_radius + ally.radius + sweep
                    + ally.track.velocity.norm() * (t - last)):
                return False
        last = t
    return True


def _safe_cone(scene, origin_at, epoch, bearing, half, target, battery, pad):
    if scene.terrain is None or scene.allies is None:
        return False
    if not scene.terrain and not scene.allies:
        return True
    speed = battery.speed_kn * KNOT
    maximum = battery.range_km / speed
    # Fan edge-to-centre chord <= radius * angular width (in radians).
    widening = speed * radians(half)
    v = unit(bearing) * speed
    length = (target.at(epoch) - origin_at).norm() + target.radius + pad
    until = min(maximum, length / max(1e-6, speed - target.body.velocity.norm()))
    for rock in scene.terrain:
        if corridor_distance(origin_at - rock.point, v, until, rock.radius + pad, widening) <= 0:
            return False
    for ally in scene.allies:
        if ally.track.turn_dps or corridor_distance(
                origin_at - ally.track.at(epoch), v - ally.track.velocity,
                maximum, ally.radius + pad, widening) <= 0:
            return False
    return True


def wave(ship, mounts, course, target, scene, epoch, budget, offsets=None):
    """Common camera interval for *any* order of the specified ready mounts.

    Each sequential time slot is tested against the entire spread, independent
    of actual lane order. Check both a group anchored at press and a moving pivot.
    """
    offsets = offsets or {}
    battery = ship.tubes
    if not mounts or not set(mounts).issubset(starboard(ship)):
        return None
    duration = max(m.interval_s * (m.barrels - 1) for m in mounts)
    if epoch < 0 or epoch + duration + budget.time_error > course.times[-1] + 1e-9:
        return None
    own = course.at(epoch)
    rel = target.at(epoch) - centre(own)
    heading = own.heading_deg
    # The two kilometre boundary applies at release, never to pre-rotation.
    if rel.norm() > 2. or rel.dot(unit(heading + 90)) <= 0:
        return None
    speed = battery.speed_kn * KNOT
    allowed = Band(heading, heading + 180.)
    probes = []
    samples = {}
    for mount in mounts:
        bias = offsets.get(mount.key, 0.)
        if not isfinite(bias):
            return None
        base = origin(own, mount.offset)
        for i in range(mount.barrels):
            t = epoch + i * mount.interval_s
            if t not in samples:
                pose = course.at(t)
                other = target.at(t) - centre(pose)
                if other.norm() > 2. or other.dot(unit(pose.heading_deg + 90.)) <= 0:
                    return None
                samples[t] = pose
            pose = samples[t]
            start = origin(pose, mount.offset)
            drift = difference(pose.heading_deg, heading)
            # Cover both held world direction and yaw carried with the ship.
            # Erode for uncertainty in release timing, own motion and target motion.
            shrink = budget.position_error + budget.time_error * (
                target.body.velocity.norm() + abs(radians(target.body.turn_dps)) * target.radius
                + max(abs(own.speed_knots), abs(pose.speed_knots)) * KNOT
                + abs(radians(pose.yaw_rate_deg_s)) * mount.offset.norm())
            error = budget.yaw_error + budget.time_error * abs(pose.yaw_rate_deg_s)
            half = mount.fans[0] * budget.fan_factor + error
            sector = _arc(mount).shift(pose.heading_deg - bias).inset(error)
            allowed = allowed.intersect(sector)
            if allowed is None:
                return None
            for point in ((base,) if i == 0 else (base, start)):
                reachable = fan_interval(target, point, t, speed, battery.arming_s,
                                         battery.range_km, erosion=shrink)
                if reachable is None:
                    return None
                free = unwrap(reachable, heading + 90.).inset(half)
                if free is None:
                    return None
                free = free.shift(-bias)
                for yaw_shift in (0., drift):
                    allowed = allowed.intersect(free.shift(-yaw_shift))
                    if allowed is None:
                        return None
                probes.append((point, t, bias, half + abs(drift), shrink))
    last = samples[max(samples)]
    other = target.at(max(samples)) - centre(last)
    forward = other.dot(unit(last.heading_deg))
    between = target.at(epoch) - centre(own)
    # Approximate aspect only for reporting. Admission comes from the moving
    # footprints at their individual arrival times above.
    impact = epoch + between.norm() / speed
    aspect = abs(difference(allowed.aim, target.facing(impact)))
    return Wave(epoch, allowed, allowed.aim, tuple(probes), rel.norm(),
                heading, forward, min(aspect, 180 - aspect))


def safe(shot, ship, target, scene):
    return all(_safe_cone(scene, start, t, shot.yaw + bias, half, target, ship.tubes, pad)
               for start, t, bias, half, pad in shot.forecast)


def _pair(first, second, mounts, budget, frame, ship, initial):
    # Keep group 1's direction through its final tube, then prepare the next.
    span = max((m.barrels - 1) * m.interval_s for m in mounts)
    gap = second.epoch - first.epoch
    free = gap - span - 2 * budget.time_error
    if free < 0 or gap < budget.acknowledgement + budget.trigger + budget.time_error:
        return None
    camera = budget.camera_dps * free
    delta = min(m.dps for m in mounts) * free
    turn = difference(second.heading, first.heading)
    travel = Band(-camera, camera).intersect(Band(turn - delta, turn + delta))
    if not travel:
        return None
    band = first.band.intersect(Band(second.band.low - travel.high, second.band.high - travel.low))
    if not band:
        return None
    issue = first.epoch - budget.trigger
    if issue < 0:
        return None
    selected = frame.selection.matches('torpedo', ship.tubes.ammo_id)
    switch = 0. if selected else budget.switch
    if issue < switch:
        return None
    for m in mounts:
        status = frame.status[m.key]
        if status.ready_in > issue:
            return None
        cur = difference(status.world_yaw, initial.heading_deg)
        if not _arc(m).contains(cur):
            return None
        angle = first.heading + cur - status.camera_offset
        budget_yaw = (issue - switch) * m.dps
        band = band.intersect(Band(angle - budget_yaw, angle + budget_yaw))
        if not band:
            return None
    cam = first.heading + 90 + difference(frame.camera, first.heading + 90)
    band = band.intersect(Band(cam - issue * budget.camera_dps, cam + issue * budget.camera_dps))
    if not band:
        return None
    # Maximize the smaller angular reserve at the two release times. Feasibility
    # of the two inset intervals is linear in a common margin.
    margin = min(first.band.reserve, second.band.reserve,
                 band.high - first.band.low, first.band.high - band.low,
                 second.band.high - travel.low - band.low,
                 band.high + travel.high - second.band.low,
                 (second.band.high - first.band.low - travel.low) / 2,
                 (first.band.high + travel.high - second.band.low) / 2)
    margin = max(0., margin - 1e-8)
    a, b = first.band.inset(margin), second.band.inset(margin)
    if not a or not b:
        return None
    fit = band.intersect(a)
    fit = fit.intersect(Band(b.low - travel.high, b.high - travel.low)) if fit else None
    if not fit:
        return None
    yaw1 = fit.aim
    tail = b.intersect(travel.shift(yaw1))
    if tail is None:
        return None
    yaw2 = tail.aim
    preparation = max(abs(yaw1 - cam) / budget.camera_dps,
                      switch + max(abs(difference(yaw1 + frame.status[m.key].camera_offset - first.heading,
                                      frame.status[m.key].world_yaw - initial.heading_deg)) / m.dps
                                   for m in mounts))
    return Pass(max(0., issue - preparation), first.at_yaw(yaw1), second.at_yaw(yaw2), margin,
                abs(yaw2 - yaw1 - turn) / max(1e-9, free))


def plan_pass(ship, course, target, scene, frame, budget, *, before_crossing=True):
    """Find one robust pair on the authorized trajectory. No weapon fallback."""
    from wows_autopilot.fleet_motion import hull_capsule
    mounts = starboard(ship)
    if (course.models[0].identity['ship_parameter_id'] != ship.parameter or
            not frame.course_clear or not frame.in_control or frame.pending or
            frame.target != target.body or frame.selection.torpedoes != ship.tubes.ammo_id
            or any(m.key not in frame.status or not frame.status[m.key].intact for m in mounts)):
        return None
    total = course.times[-1]
    if not clear_run(course, target, sum(hull_capsule(ship.parameter)), scene, total):
        return None
    offsets = {m.key: frame.status[m.key].camera_offset for m in mounts}
    initial = course.at(0.)
    pending = []
    best = None
    for i in range(ceil(total / budget.step)):
        epoch = budget.trigger + i * budget.step
        if epoch > total:
            break
        shot = wave(ship, mounts, course, target, scene, epoch, budget, offsets)
        if shot is None or (before_crossing and shot.lookahead <= 0.):
            continue
        pending = [p for p in pending if epoch - p.epoch <= budget.max_gap + 1.e-8]
        for first in pending:
            if (best and min(first.band.reserve, shot.band.reserve) <= best.spare
                    or epoch - first.epoch < budget.acknowledgement + budget.trigger):
                continue
            pair = _pair(first, shot, mounts, budget, frame, ship, initial)
            if (pair and (not best or pair.spare > best.spare) and safe(pair.first, ship, target, scene)
                    and safe(pair.second, ship, target, scene)):
                best = pair
        pending.append(shot)
    return best


def lanes(ship, course, shot, mount, *, moving=True, outer=None, bias=0., carry=False):
    if mount not in starboard(ship):
        raise ValueError('not a starboard tube')
    battery = ship.tubes
    # Nominal lane-centre spacing. fan_interval tested the whole continuous
    # aperture for every emission, not just this illustrative assignment.
    offset = mount.fans[0] / mount.barrels if outer is None else outer
    for i, angle in enumerate((offset, 0., -offset)):
        t = shot.epoch + i * mount.interval_s
        pose = course.at(t if moving else shot.epoch)
        shift = difference(course.at(t).heading_deg, shot.heading) if carry else 0.
        yield Lane(mount.key, i, origin(pose, mount.offset), t, shot.yaw + bias + shift + angle,
                   battery.speed_kn * KNOT, battery.arming_s, battery.range_km)
