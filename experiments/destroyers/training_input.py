"""Binding of read-only Ocean training observations to the right-launcher experiment."""
import math
import numpy as np
from collections import deque
from dataclasses import dataclass, replace
from datetime import datetime, timezone

from .motion import Contact, XY, KNOT, centre, unit, difference
from .coverage import Footprint
from .effects import armed_profile, speed_branches
from .profiles import audited
from .window import MountStatus, Selection, Snapshot
from wows_autopilot.control_rollout import MotionState, Controls
from wows_autopilot.fleet_motion import resolve, fleet_model
from wows_autopilot.runtime_paths import build_directory


SOURCE = build_directory() / 'res_mods/PnFMods/StarboardLab'


def age(data):
    return datetime.now(timezone.utc).timestamp() - datetime.fromisoformat(
        data['utc']).replace(tzinfo=timezone.utc).timestamp()


def point(pos):
    if len(pos) != 2 or not all(math.isfinite(p) and abs(p) < 2400 for p in pos):
        raise ValueError('invalid local training position')
    return XY(pos[0] * .03, pos[1] * .03)


def estimate(history, time, pos, heading):
    if history and (time <= history[-1][0] or time - history[-1][0] > .33):
        history.clear()
    history.append((time, pos, heading))
    while history and history[0][0] < time - .84:
        history.popleft()
    if len(history) < 4 or time - history[0][0] < .31:
        return XY(0., 0.), 0., False
    avg = sum(r[0] - time for r in history) / len(history)
    scale = x = z = rot = 0.
    for t, p, h in history:
        d = t - time - avg
        scale += d * d
        x += (p.x - pos.x) * d
        z += (p.north - pos.north) * d
        rot += difference(h, heading) * d
    v = XY(x / scale, z / scale)
    return v, rot / scale, v.norm() < .24 and abs(rot / scale) < 30.


def track_contact(entries, time, xy, yaw):
    """Estimate velocity once per actual HUD change, project to the camera epoch.

    Repeated render observations establish continued visibility, not extra
    position fixes. Never reuse a lost contact or coast through a long gap.
    """
    if entries and (time <= entries[-1][0] or time - entries[-1][0] > .42):
        entries.clear()
    entries.append((time, xy, yaw))
    while entries and entries[0][0] < time - 1.5:
        entries.popleft()
    samples = []
    for r in entries:
        if not samples or (samples[-1][1] - r[1]).norm() > .00005:
            samples.append(r)
    if len(entries) < 4 or time - entries[0][0] < .6:
        return xy, yaw, XY(0., 0.), 0., False
    if max((xy - p).norm() for _, p, _ in entries) < .002:
        return xy, yaw, XY(0., 0.), 0., True
    # Leading edge of the first plateau may predate the retained history.
    samples = samples[1:]
    if len(samples) < 4 or samples[-1][0] < time - .32 or samples[-1][0] - samples[0][0] < .52:
        return xy, yaw, XY(0., 0.), 0., False
    base = samples[-1][0]
    ticks = np.asarray([tr - base for tr, _, _ in samples])
    d = np.array([(p.x, p.north, difference(az, yaw)) for _, p, az in samples])
    terms = np.column_stack((np.ones(len(ticks)), ticks))
    fit, _, rank, _ = np.linalg.lstsq(terms, d, rcond=None)
    residual = d - terms @ fit
    valid = rank == 2 and np.max(np.abs(residual[:, :2])) < .012
    v = XY(float(fit[1, 0]), float(fit[1, 1]))
    rate = float(fit[1, 2])
    if not valid or v.norm() > .22 or abs(rate) > 25:
        return xy, yaw, XY(0., 0.), 0., False
    elapsed = time - base
    return (XY(float(fit[0, 0]), float(fit[0, 1])) + v * elapsed,
            yaw + float(fit[0, 2]) + rate * elapsed, v, rate, True)


def instantaneous(history):
    """Endpoint derivative from high-rate local coordinates, never HUD or future speed."""
    if len(history) < 12 or history[-1][0] - history[0][0] < .52:
        return None
    t = np.asarray([r[0] - history[-1][0] for r in history])
    if np.max(np.diff(t)) > .13:
        return None
    xy = np.asarray([r[1] for r in history])
    design = np.column_stack((np.ones(len(t)), t, t*t))
    terms, _, rank, _ = np.linalg.lstsq(design, xy, rcond=None)
    if rank != 3 or np.max(np.abs(xy - design @ terms)) > .004:
        return None
    vx, vn = terms[1]
    if math.hypot(vx, vn) > .22 or not all(map(math.isfinite, (vx, vn))):
        return None
    return XY(float(vx), float(vn))


def gear_names(row):
    modern, flags = [[v for v in group if v not in (None, {})] for group in row['equipment']]
    if not all(v.get('iconPath', '').endswith('.png') for v in modern + flags):
        raise ValueError('unobserved equipment')
    return tuple([v['iconPath'].rsplit('icon_modernization_', 1)[1][:-4] for v in modern] +
                 [v['iconPath'].rsplit('/', 1)[1][:-4] for v in flags])


def motion_config(parameter, row):
    boost = any(c.get('currentState') == 3 and 'SpeedBooster' in c.get('icon', '') for c in row['abilities'])
    cfg = resolve(parameter, gear_names(row), boost=boost)
    if row['swift'] is None:
        raise ValueError('unknown commander')
    hidden = bool(row['swift'])
    ship = armed_profile(cfg, learned=hidden, torpedo_speed=row.get('torpedo_speed'),
                         torpedo_reload=row.get('torpedo_reload'))
    # A valid current panel takes precedence over possible concealment.
    cap = row['panel'].get('maxSpeed')
    if cap is not None and (type(cap) not in (float, int) or not 15 < cap < 75):
        raise ValueError('unverified speed panel value')
    effective, = speed_branches(cfg, learned=hidden, detected=True, panel_kn=cap).values()
    model, _ = fleet_model(effective)
    return ship, model


def mount_status(ship, sample, pose):
    rows = audited()['ships'][str(ship.parameter)]['torpedoes']
    kit, = [p for p in rows.values() if p['ammo_id'] == sample['ammo']]
    by_xy = {tuple(r['hud_xy']): r['hardpoint'] for r in kit['mounts']}
    if len(by_xy) != 4 or len(sample['tubes']) != 4 or len(sample['modules']) != 4:
        raise ValueError('four launcher observations required')
    observed = {}
    for tube in sample['tubes']:
        key = by_xy.get((tube.get('x'), tube.get('y')))
        if (key is None or key in observed or tube.get('type') != 2 or
                tube.get('id') != tube.get('index') * 256 + 2):
            raise ValueError('unverified launcher HUD binding')
        observed[key] = tube
    bound, states, detail = [], {}, {}
    coords = [((point(q['pos']) - centre(pose)).rotated(-pose.heading_deg), q['hp'])
              for q in sample['modules']]
    # Match actual offsets within a side by *order*, even with both stations aft.
    for side in (-1, 1):
        model = sorted((m for m in ship.tubes.mounts if side * m.offset.x > 0),
                       key=lambda x: x.offset.north)
        local = sorted(((p, hp) for p, hp in coords if p.x * side > .002),
                       key=lambda q: q[0].north)
        if len(local) != 2 or len(model) != 2 or local[1][0].north - local[0][0].north < .02:
            raise ValueError('ambiguous platform geometry')
        for m, (off, hp) in zip(model, local):
            if (off - m.offset).norm() > .02 or not math.isfinite(hp):
                raise ValueError('launcher geometry differs from reference')
            bound.append(replace(m, offset=off, measured=True))
            tube = observed[m.key]
            marker = tube.get('marker') or {}
            good = (marker.get('rotated') is True and marker.get('invalid') is False
                    and marker.get('unreachable') is False)
            detail[m.key] = tube['state']
            states[m.key] = MountStatus(math.degrees(tube['yaw']), 0. if tube['state'] == 1 else 999.,
                                        hp > 0 and tube.get('status') == 0, 0., good)
    return replace(ship, tubes=replace(ship.tubes, mounts=tuple(bound))), states, detail


@dataclass
class Sample:
    row: dict
    self_state: MotionState
    control: Controls
    target: Footprint
    snapshot: Snapshot
    ship: object
    model: object
    ready: dict
    settled: bool
    helm_forecast: object = None


class TrainingSession:
    def __init__(self, plan):
        self.plan = plan
        self.own, self.other = deque(), deque()
        self.identity = None
        self.config = None
        self.last_seq = 0
        self.locked = False
        self.generation = 0

    def validate(self, row):
        info, plan = row['info'], self.plan
        if (row['run'] != plan['run'] or row['session'] != plan['session']
                or info['battleType'] != 'TrainingBattle' or info['scenario'] != 'ST_Test'
                or info['mapName'] != 'IDS_SPACES/00_CO_OCEAN' or info['isReplayPlaying'] is not False
                or not row['active'] or row['self'] == row['opponent']):
            raise ValueError('not the armed live Ocean training')
        me = row['poses'].get(str(row['self']))
        if not me or me['parameter'] != plan['own'] or me['hp'] <= 0:
            raise ValueError('own invalid')
        if not set(row['poses']).issubset({str(row['self']), str(row['opponent'])}):
            raise ValueError('not a duel')
        other = row['poses'].get(str(row['opponent']))
        if other and (other['parameter'] != plan['other'] or other['hp'] <= 0):
            raise ValueError('target identity or health changed')
        current = (row['self'], row['opponent'], row['session'], row['ammo'])
        if self.identity is not None and current != self.identity:
            raise ValueError('ship, ammunition or session changed')
        self.identity = current
        if row['seq'] <= self.last_seq:
            raise ValueError('old observation')
        self.last_seq = row['seq']
        camera = row['camera']
        if camera['observing'] is not False or camera['isTactical'] is not False or camera['isBinocular'] is not False:
            raise ValueError('not in the wide training camera')
        return me, other

    def read(self, row):
        me, other = self.validate(row)
        signature = (gear_names(row), row['swift'], row.get('torpedo_speed'), row.get('torpedo_reload'), row['panel'].get('maxSpeed'),
                     tuple((s['icon'], s['currentState']) for s in row['abilities']))
        if self.config != signature:
            self.ship, self.model = motion_config(me['parameter'], row)
            self.config = signature
        if row['ammo'] != self.ship.tubes.ammo_id:
            raise ValueError('unbound torpedo identity')
        axis = {c['type']: c for c in row['controls']}
        if any(axis[k]['jammed'] is not False for k in (0, 1)):
            raise ValueError('damaged controls')
        control = Controls(axis[0]['state'], axis[1]['state'])
        p, h, t = point(me['pos']), math.degrees(me['yaw']), row['time']
        v, turn, fresh = estimate(self.own, t, p, h)
        raw = axis[0]['value']
        direct = instantaneous(self.own)
        if direct is not None:
            v = direct
        else:
            fresh = False
        speed = math.copysign(v.norm() / KNOT, v.dot(unit(h))) if fresh else raw
        if not -25. < speed < 75. or not -25. < raw < 75.:
            raise ValueError('unreasonable speed channel')
        limits = self.model.parameters.propulsion
        slip = difference(h, v.bearing()) if v.norm() > .025 else 0.
        power = limits.power_forward * min(1., max(0., speed / limits.max_forward)) ** 2
        if control.telegraph == 4 and speed > .6 * limits.max_forward:
            power = limits.power_forward
        rudder = max(-1., min(1., axis[1]['value'] / math.radians(30.)))
        pose = MotionState(p.x, p.north, h, speed, rudder, turn, power,
                           control.telegraph, course_slip_deg=slip)
        ship, states, detail = mount_status(self.ship, row, pose)
        if other is None:
            self.other.clear()
            self.locked = False
            return Sample(row, pose, control, None, None, ship, self.model, detail, False)
        q, yaw = point(other['pos']), math.degrees(other['yaw'])
        q, yaw, velocity, omega, stable = track_contact(self.other, t, q, yaw)
        target = Footprint.measured(other['parameter'], Contact(row['opponent'], q, velocity, omega), yaw)
        lock = type(row['lock']) is int and bool(row['lock'] & 4)
        if lock and not self.locked:
            self.generation += 1
        self.locked = lock
        snapshot = Snapshot(target.body, (row['opponent'], self.generation) if lock else None,
                            target.radius, target.width, math.degrees(row['camera']['yaw']),
                            Selection(row['slot'], None, row['ammo']), states, True, True)
        return Sample(row, pose, control, target, snapshot, ship, self.model, detail, fresh and stable)
