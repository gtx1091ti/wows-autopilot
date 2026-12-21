"""Offline HE and knife-attack window search on a pre-approved course.

A projection is never authority to release. The game, not the solver, chooses
the launcher from the ready pool. Intersect every plausible launcher's camera
interval. Re-solve against a new observation before certifying a simulated click.
"""
from collections import Counter
from dataclasses import dataclass, replace
from functools import cache
from math import asin, ceil, degrees, isfinite
from typing import Literal

from .motion import Contact, centre, difference, unit
from .intercept import solve

Weapon = Literal['he', 'torpedo']


@dataclass(frozen=True)
class Timing:
    switch_s: float
    camera_start_s: float
    camera_dps: float
    trigger_s: float
    jitter_s: float
    tick_s: float
    # Can mounts begin following the command while changing weapons?
    traverse_during_switch: bool = False

    def __post_init__(self):
        values = (self.switch_s, self.camera_start_s, self.camera_dps,
                  self.trigger_s, self.jitter_s, self.tick_s)
        if (not all(map(isfinite, values)) or min(values) < 0 or self.tick_s <= 0
                or self.camera_dps <= 0 or self.jitter_s > self.trigger_s):
            raise ValueError('invalid timing profile')


@dataclass(frozen=True)
class MountStatus:
    world_yaw: float
    ready_in: float
    intact: bool
    # Calibrated camera bias after any geometric convergence is applied.
    camera_offset: float
    aligned: bool = False

    def __post_init__(self):
        if not all(map(isfinite, (self.world_yaw, self.camera_offset, self.ready_in))) or self.ready_in < 0:
            raise ValueError('invalid mount status')


@dataclass(frozen=True)
class Selection:
    # selectedWeapon, NOT activeIdWeapon. A torpedo slot can still report AP.
    slot: int | None
    main: int | None
    torpedoes: int | None

    def matches(self, weapon, ammo):
        if type(self.slot) is not int or type(ammo) is not int:
            return False
        if weapon == 'torpedo':
            return self.slot == 2 and self.torpedoes == ammo
        return weapon == 'he' and self.slot == 0 and self.main == ammo


@dataclass(frozen=True)
class Snapshot:
    # Identity includes an observation generation. Reacquisition of the same
    # entity must not revive an expired fire solution or a stale movement plan.
    target: Contact
    lock: tuple[int, int] | None
    hull_radius: float  # conservative circumscribed radius for arming
    aim_radius: float   # inner projected half-width after uncertainty, km
    camera: float
    selection: Selection
    status: dict[str, MountStatus]
    course_clear: bool
    in_control: bool
    pending: bool = False

    def __post_init__(self):
        if not all(map(isfinite, (self.camera, self.hull_radius, self.aim_radius))) or not (
                0 < self.aim_radius <= self.hull_radius):
            raise ValueError('invalid snapshot geometry')


@dataclass(frozen=True)
class Opportunity:
    weapon: Weapon
    lock: tuple[int, int]
    ammo: int
    issue_in: float
    release_in: float
    camera_yaw: float
    keys: tuple[str, ...]
    barrels: int
    margin_deg: float
    flight_s: tuple[float, ...]


@dataclass(frozen=True)
class Decision:
    plan: Opportunity | None
    reason: str
    rejected: dict


def guard(snapshot):
    if snapshot.in_control is not True:
        return 'manual'
    if snapshot.pending is not False:
        return 'pending_receipt'
    if snapshot.course_clear is not True:
        return 'navigation_veto'
    if type(snapshot.selection.slot) is not int or snapshot.selection.slot not in (0, 2):
        return 'unknown_weapon'
    if snapshot.lock is None or snapshot.lock[0] != snapshot.target.uid:
        return 'no_current_lock'
    return None


def _sight(shot, pose, he):
    # Gun sights designate a point, not parallel rays from every barrel.
    # Torpedo tubes instead follow the common camera yaw plus their own bias.
    return shot.end - (centre(pose) if he else shot.start)


def _muzzle(yaw, status, shot, pose, he):
    orientation = yaw + status.camera_offset
    if not he:
        return orientation
    reticle = centre(pose) + unit(orientation) * _sight(shot, pose, True).norm()
    return (reticle - shot.start).bearing()


def _evaluate(battery, at, frame, scene, timing, weapon, issue, *, check_now=False):
    """Compare concurrent camera/traverse/switch readiness, never add their times."""
    switch = 0. if frame.selection.matches(weapon, battery.ammo_id) else timing.switch_s
    if issue + 1e-9 < switch:
        return None, 'switch'
    ready = []
    for mount in battery.mounts:
        state = frame.status.get(mount.key)
        if state is None:
            return None, 'unknown_mount'
        if state.intact is True and state.ready_in <= issue + 1e-9:
            ready.append((mount, state))
    if not ready:
        return None, 'unready'
    when = issue + timing.trigger_s
    middle = at(when)
    own = at(0.)
    issue_heading = at(issue).heading_deg
    camera_reach = max(0., issue - timing.camera_start_s) * timing.camera_dps
    rotate_for = max(0., issue - (0. if timing.traverse_during_switch else switch))
    poses = None
    he = weapon == 'he'
    if not he and (frame.target.at(when) - centre(middle)).norm() > 2.:
        return None, 'outside_experiment'
    # Work in the signed neighbourhood of the first ray, never average 359 and 1.
    anchor = None
    rows = []
    unreachable = 0
    for mount, status in ready:
        mid = solve(battery, mount, middle, frame.target, when)
        if mid is None:
            if he:
                unreachable += 1
                continue
            return None, 'outside_ballistic_range'
        if not mount.can_fire(mid.angle - middle.heading_deg):
            continue
        if check_now and (not status.aligned or not mount.can_fire(status.world_yaw - own.heading_deg)):
            if he:
                continue
            return None, 'unconfirmed_rotation'
        sight = _sight(mid, middle, he)
        distance = sight.norm()
        if min(distance, mid.distance) <= frame.aim_radius:
            return None, 'invalid_near_geometry'
        centre_yaw = sight.bearing() - status.camera_offset
        half = degrees(asin(frame.aim_radius / distance))
        # A candidate must at least cover its central sample. Reject impossible
        # motion early, but never grant based on this bound. HE can fire subsets.
        if not he and not check_now:
            if abs(difference(centre_yaw, frame.camera)) > camera_reach + half + 1e-8:
                return None, 'camera_slew'
            gap = abs(difference(mid.angle - issue_heading, status.world_yaw - own.heading_deg))
            if gap > mount.dps * rotate_for + half + 1e-8:
                return None, 'mount_slew'
        if poses is None:
            probes = sorted({when - timing.jitter_s, when, when + timing.jitter_s})
            poses = [(t, at(t)) for t in probes]
            if not he and any((frame.target.at(t) - centre(pose)).norm() > 2. for t, pose in poses):
                return None, 'outside_experiment'
        shots = [mid if t == when else solve(battery, mount, pose, frame.target, t)
                 for t, pose in poses]
        if any(s is None for s in shots):
            if he:
                unreachable += 1
                continue
            return None, 'outside_ballistic_range'
        if anchor is None:
            anchor = centre_yaw
        offset = difference(centre_yaw, anchor)
        low, high = offset - half, offset + half
        for shot, (_, pose) in zip(shots, poses):
            if shot is mid:
                continue
            sight = _sight(shot, pose, he)
            distance = sight.norm()
            if min(distance, shot.distance) <= frame.aim_radius:
                return None, 'invalid_near_geometry'
            tolerance = degrees(asin(frame.aim_radius / distance))
            offset = difference(sight.bearing() - status.camera_offset, anchor)
            low, high = max(low, offset - tolerance), min(high, offset + tolerance)
        if not check_now and abs(difference(centre_yaw, frame.camera)) > camera_reach + half + 1e-8:
            return None, 'camera_slew'
        rows.append((mount, status, shots, low, high))
    if not rows:
        return None, 'outside_ballistic_range' if unreachable == len(ready) else 'sector'
    low, high = max(r[3] for r in rows), min(r[4] for r in rows)
    if high < low:
        return None, 'no_common_angle'
    # Aim at the middle of the robust overlap, not the edge of the target.
    # The final receipt check uses the observed camera angle, not this ideal.
    yaw = frame.camera if check_now else (anchor + (low + high) / 2) % 360
    off = difference(yaw, anchor)
    if off < low - 1e-8 or off > high + 1e-8:
        return None, 'camera_error'
    if not check_now and abs(difference(yaw, frame.camera)) > camera_reach + 1e-8:
        return None, 'camera_slew'
    keys, times, barrels = [], [], 0
    for mount, status, shots, _, _ in rows:
        mid = len(shots) // 2
        aim = _muzzle(yaw, status, shots[mid], poses[mid][1], he)
        relative = aim - issue_heading
        travel = mount.traverse(status.world_yaw - own.heading_deg, relative)
        if not check_now and travel > mount.dps * rotate_for + 1e-8:
            if he:
                continue
            return None, 'mount_slew'
        for (_, pose), shot in zip(poses, shots):
            aim = _muzzle(yaw, status, shot, pose, he)
            if not mount.can_fire(aim - pose.heading_deg):
                return None, 'sector_edge'
            # If the client reports a muzzle still pointed elsewhere, an aligned
            # camera alone is not discharge evidence.
            if check_now:
                tolerance = degrees(asin(frame.aim_radius / shot.distance))
                if abs(difference(status.world_yaw, shot.angle)) > tolerance:
                    return None, 'muzzle_error'
            direction = status.world_yaw if check_now else aim
            ray = replace(shot, angle=direction, end=shot.start + unit(direction) * shot.distance)
            denial = scene.obstruction(battery, mount, ray, frame.target, frame.hull_radius)
            if denial:
                return None, denial
        keys.append(mount.key)
        barrels += mount.barrels
        times.append(shots[len(shots) // 2].flight)
    if not keys:
        return None, 'mount_slew'
    # Near a sector transition, another ready tube may enter the game-selected
    # set even though its individual centre solution was just outside its arc.
    if not he:
        for mount, status in ready:
            if mount.key not in keys and any(mount.can_fire(
                    yaw + status.camera_offset - pose.heading_deg) for _, pose in poses):
                return None, 'unaccounted_launcher'
    return Opportunity(weapon, frame.lock, battery.ammo_id, issue, when, yaw,
                       tuple(keys), barrels, max(0., min(high - off, off - low)), tuple(times)), 'ok'


def search(ship, course, frame, scene, timing, horizon_s):
    """Single-angle diagnostics. StarboardPass alone evaluates a six-torpedo attack."""
    if ship.parameter != course.models[0].identity['ship_parameter_id']:
        return Decision(None, 'wrong_hull', {})
    veto = guard(frame)
    if veto:
        return Decision(None, veto, {})
    if (not timing.trigger_s + timing.jitter_s <= horizon_s <= course.times[-1] + 1e-9
            or not isfinite(horizon_s)):
        raise ValueError('insufficient or invalid forecast')
    # Cache only for this snapshot. A new command, skill state or frame always
    # gets a fresh trajectory. The camera never holds this decision across ticks.
    at = cache(course.at)
    last = horizon_s - timing.trigger_s - timing.jitter_s
    denials = Counter()
    if ship.role == 'knife_destroyer':
        if ship.tubes is None or frame.selection.torpedoes != ship.tubes.ammo_id:
            return Decision(None, 'unknown_tubes', {})
        from .strike import starboard
        paths = [('torpedo', replace(ship.tubes, mounts=starboard(ship)))]
    elif ship.role == 'he_gun_destroyer':
        paths = [('he', ship.main)]
    else:
        return Decision(None, 'unknown_role', {})
    for weapon, battery in paths:
        rated = {m.key: m for m in battery.mounts}
        best, best_rate = None, 0.
        # A ready reticle need not travel to the centre of a window it already
        # occupies. Check actual rotation and trajectory, not just screen yaw.
        check = frame.selection.matches(weapon, battery.ammo_id)
        for i in range(-1 if check else 0, ceil(last / timing.tick_s) + 1):
            issue = min(last, max(0, i) * timing.tick_s)
            if best and sum(m.barrels / (m.reload_s + issue) for m in battery.mounts) <= best_rate:
                break
            plan, reason = _evaluate(battery, at, frame, scene, timing, weapon, issue,
                                     check_now=i == -1)
            if plan is None:
                denials[weapon + ':' + reason] += 1
                continue
            if weapon == 'torpedo':
                return Decision(plan, 'window', dict(denials))
            rate = sum(rated[k].barrels / (rated[k].reload_s + issue) for k in plan.keys)
            if rate > best_rate:
                best, best_rate = plan, rate
        if best:
            return Decision(best, 'window', dict(denials))
    return Decision(None, 'no_window', dict(denials))


def review(ship, course, frame, scene, timing, previous):
    """Pure current-frame simulation. Never reuse the earlier aim, state or clock."""
    if ship.parameter != course.models[0].identity['ship_parameter_id']:
        return Decision(None, 'wrong_hull', {})
    veto = guard(frame)
    if veto:
        return Decision(None, veto, {})
    if frame.lock != previous.lock:
        return Decision(None, 'changed_lock', {})
    battery = ship.main if previous.weapon == 'he' else ship.tubes
    if battery is None or previous.ammo != battery.ammo_id or not frame.selection.matches(previous.weapon, previous.ammo):
        return Decision(None, 'wrong_ammo', {})
    if ship.role == 'knife_destroyer':
        if previous.weapon != 'torpedo':
            return Decision(None, 'wrong_weapon', {})
        from .strike import starboard
        battery = replace(battery, mounts=starboard(ship))
    if previous.weapon == 'torpedo' and not all(m.measured for m in battery.mounts):
        return Decision(None, 'unverified_pivots', {})
    current, reason = _evaluate(battery, course.at, frame, scene, timing, previous.weapon,
                                0., check_now=True)
    if current and current.keys != previous.keys:
        return Decision(None, 'changed_mount_set', {})
    return Decision(current, reason, {})
