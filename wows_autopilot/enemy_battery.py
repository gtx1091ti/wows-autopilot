"""Per-contact evidence, never a licence to turn broadside or to fire."""
from __future__ import annotations
from .client_data import profile as client_profile

from dataclasses import dataclass
from functools import lru_cache
import json
import math

from .artillery_packets import aim_estimate, UNKNOWN_BARREL

BUILD=client_profile.build()

MAX_AIM_AGE = 2.5
MAX_SYNC_AGE = 1.5
MASK_WINDOW = .75


def delta(a,b):
    return (a-b+180.) % 360.-180.


@lru_cache(maxsize=1)
def profiles():
    path = client_profile.fleet_asset('fire-profiles.json')
    doc = json.loads(path.read_bytes())
    if doc.get('build') != BUILD or doc.get('schema') != 1 or not doc.get('ships') or not doc.get('shells'):
        raise ValueError('incompatible fire profiles')
    return doc


@dataclass(frozen=True, slots=True)
class Mount:
    reload_min: float
    reload_max: float
    barrels: int
    base: float | None
    train_dps: float | None


def common(values):
    values = set(values)
    return values.pop() if len(values)==1 else None


def resolve(options):
    """Only align by index where all remaining configurations agree."""
    if not options or any(not b['indexed'] for b in options):
        return ()
    size = common(len(b['mounts']) for b in options)
    if not size or size>32:
        return ()
    mounts = []
    for i in range(size):
        rows = [b['mounts'][i] for b in options]
        reloads = [r['reload'] for r in rows]
        mounts.append(Mount(min(reloads),max(reloads),max(row['barrels'] for row in rows),
                            common(r.get('base') for r in rows),common(r.get('rotation') for r in rows)))
    return tuple(mounts)


@dataclass(slots=True)
class Gun:
    last: float | None = None
    action: float | None = None
    projectile: float | None = None
    group: int | None = None
    observed_interval: float | None = None
    sync: tuple | None = None
    evidence: str | None = None
    firing_bearing: float | None = None
    count: int = 0
    bearing_anchor: tuple | None = None
    fastest_repeat: float | None = None

    def discharge(self, at, group=None, bearing=None):
        # A mask is an animation at the gun. The later packet may contain
        # several barrels, or no gun ID if it arrived already in flight.
        if self.last is not None and at < self.last:
            return False
        if group is None:
            if self.action == at:
                return False
            self.action = at
        else:
            if self.group == group and self.projectile is not None and at-self.projectile <= MASK_WINDOW:
                return False
            self.group, self.projectile, self.firing_bearing = group, at, bearing
            if (self.action is not None and self.last == self.action and self.evidence == 'mask'
                    and 0 <= at-self.action <= MASK_WINDOW):
                self.evidence = 'mask_and_round'
                return False
        self.observed_interval = None if self.last is None else at-self.last
        if self.observed_interval is not None and self.observed_interval > 0:
            self.fastest_repeat = min(self.fastest_repeat or math.inf, self.observed_interval)
        self.last = at
        self.count += 1
        self.evidence = 'mask' if group is None else 'round'
        if group is None:
            self.group = self.firing_bearing = self.projectile = None
            self.bearing_anchor = None
        return True

    def describe(self, index, spec, now, visible, heading=None, demand=None):
        result = dict(index=index, evidence=self.evidence or 'unknown')
        if self.last is not None:
            age = now-self.last
            if age >= 0:
                result.update(age_s=round(age,3), count=self.count,
                              nominal_left_s=[round(max(0.,v-age),3)
                                              for v in (spec.reload_min, spec.reload_max)])
                if self.observed_interval is not None:
                    result['last_interval_s'] = round(self.observed_interval,3)
                    # An interval can include an intentional hold. A short
                    # one may indicate a consumable, a burst or a refire.
                    if self.fastest_repeat and self.fastest_repeat+.25 < spec.reload_min:
                        result['faster_cycle_seen'] = True
                        result['short_cycle_left_s'] = round(max(0.,self.fastest_repeat-age),3)
                if self.firing_bearing is not None:
                    result['last_shot_deg'] = round(self.firing_bearing,3)
        if self.sync and visible:
            stamp, yaw, pitch, sync_heading, alive, fraction = self.sync
            if 0 <= now-stamp <= MAX_SYNC_AGE:
                result['sync'] = dict(age_s=round(now-stamp,3), local_yaw_deg=round(yaw,3),
                                      pitch_raw_deg=round(pitch,3), alive=alive, reload_raw=round(fraction,4))
                # The sync is gun-local, not a compass angle. Rear mounts
                # can be installed 180 degrees from the bow.
                if spec.base is not None and sync_heading is not None:
                    result['sync']['bearing_deg'] = round((sync_heading+spec.base+yaw)%360.,3)
        if visible and self.bearing_anchor and spec.train_dps and heading is not None:
            t,local,source = self.bearing_anchor
            age = now-t
            # The mount may have traversed relative to a moving hull.
            # Supply a widening envelope, not an invented current yaw.
            sweep = age*spec.train_dps
            if 0 <= sweep < 180:
                centre = (heading+local)%360
                result['traverse'] = dict(source=source, age_s=round(age,3),
                    carried_bearing_deg=round(centre,3),nominal_sweep_deg=round(sweep,2),
                    rate_dps=spec.train_dps)
                if demand is not None:
                    needed = max(0.,abs(delta(demand,centre))-sweep)
                    result['traverse']['min_additional_s'] = round(needed/spec.train_dps,3)
        return result


class Battery:
    """One bound enemy hull. UI identities need not match vehicle IDs."""
    def __init__(self, uid, vehicle, parameter, kind, definition):
        self.uid, self.vehicle, self.parameter, self.kind = str(uid),vehicle,parameter,kind
        self.visible, self.last_seen = True, None
        self.aim = self.heading = self.last_fire = None
        self.last_shift = None
        self.options = []
        self.ammo = {'main':set(),'secondary':set()}
        if definition and definition['kind'] == kind:
            for b in definition['groups']:
                role = b['role']
                if role == 'main':
                    self.options.append(b)
                self.ammo[role].update(a for m in b['mounts'] for a in m['ammo'])
        self.spec = resolve(self.options)
        self.guns = [Gun() for _ in self.spec]
        self.masks = self.firings = self.main_rounds = self.secondary_rounds = 0
        self.ambiguous = False

    def lose_contact(self):
        self.visible = False
        self.forget_orientation()

    def forget_orientation(self):
        self.heading = self.aim = self.last_shift = None
        for g in self.guns:
            g.sync = g.bearing_anchor = None

    def observe(self, what, data, stamp):
        if what in ('appear','aim'):
            if what == 'appear':
                self.forget_orientation()
            hint = aim_estimate(data)
            if hint and self.aim and 0<=stamp-self.aim[0]<=MAX_AIM_AGE:
                self.last_shift = delta(hint[0],self.aim[1])
            else:
                self.last_shift = None
            self.aim = (stamp,*hint) if hint is not None else None
        elif what == 'heading':
            self.heading = stamp,data
            # A vehicle's first rotation packet can trail its sync.
            for gun in self.guns:
                if gun.sync and gun.sync[3] is None and 0 <= stamp-gun.sync[0] <= .5:
                    gun.sync = (*gun.sync[:3],data,*gun.sync[4:])
        elif what == 'sync':
            index,yaw,pitch,alive,frac = data
            if index < len(self.guns):
                heading = (self.heading[1] if self.heading and 0<=stamp-self.heading[0]<=.5 else None)
                self.guns[index].sync = stamp,yaw,pitch,heading,alive,frac
                base = self.spec[index].base
                self.guns[index].bearing_anchor = (stamp,base+yaw,'syncGun') if alive and base is not None else None
        elif what == 'fire' and data:
            if not self.guns or data >> len(self.guns):
                self.ambiguous = True
                self.last_fire = stamp
                return ()
            fired = []
            for i,g in enumerate(self.guns):
                if data & (1<<i) and g.discharge(stamp):
                    fired.append(i)
            if fired:
                self.masks += 1
                self.firings += len(fired)
                self.last_fire = stamp
            return tuple(fired)
        return ()

    def projectile(self, shot):
        """Return weapon family and whether this is the only firing evidence."""
        role = 'secondary' if shot.group < 0 else 'main'
        if shot.ammo not in self.ammo[role] or (shot.barrel != UNKNOWN_BARREL
                and bool(shot.barrel & 0x8000) != (role == 'secondary')):
            return 'unknown',False
        if role == 'secondary':
            self.secondary_rounds += 1
            return role,False
        self.main_rounds += 1
        i = shot.mount
        if i is None:
            return role,False
        # Narrow stock/upgraded gun choices only by actual ammunition.
        options = [b for b in self.options if b['indexed'] and i < len(b['mounts'])
                   and shot.ammo in b['mounts'][i]['ammo']
                   and (shot.barrel>>5) < b['mounts'][i]['barrels']]
        if not options:
            self.ambiguous = True
            return role,False
        if len(options) != len(self.options):
            self.options = options
            self.spec = resolve(options)
            if len(self.spec) != len(self.guns):
                self.guns = [Gun() for _ in self.spec]
        if i >= len(self.guns):
            return role,False
        gun=self.guns[i]
        fresh = gun.discharge(shot.clock,shot.group,shot.bearing)
        if (self.visible and self.heading and 0<=shot.clock-self.heading[0]<=.75
                and gun.projectile==shot.clock and gun.firing_bearing==shot.bearing):
            gun.bearing_anchor = (gun.last,delta(shot.bearing,self.heading[1]),'dispersed_ray')
        if fresh:
            self.last_fire = shot.clock
            self.firings += 1
        return role,fresh

    def target(self, now, max_age=MAX_AIM_AGE):
        if self.visible and self.aim:
            at,yaw,distance = self.aim
            if 0 <= now-at <= max_age:
                return dict(age_s=round(now-at,3),bearing_deg=round(yaw,3),
                            range_m=round(distance),source='targetLocalPos')
        return None

    def snapshot(self, now, position=None, own=None):
        hint = self.target(now)
        if hint and self.last_shift is not None:
            hint['last_change_deg']=round(self.last_shift,3)
        if hint and position and own:
            dx,dz = own[0]-position[0],own[1]-position[1]
            line = math.degrees(math.atan2(dx,dz))%360
            hint['offset_deg'] = round(delta(hint['bearing_deg'],line),2)
            hint['range_offset_m'] = round(hint['range_m']-math.hypot(dx,dz))
        current = self.heading[1] if self.visible and self.heading and 0<=now-self.heading[0]<=MAX_SYNC_AGE else None
        guns = [gun.describe(i,spec,now,self.visible,current,hint['bearing_deg'] if hint else None)
                for i,(gun,spec) in enumerate(zip(self.guns,self.spec))]
        report = dict(id=self.uid, vehicle=self.vehicle, parameter=self.parameter, kind=self.kind,
                      visible=self.visible, aim=hint, mounts=guns, fire_count=self.firings,
                      main_rounds=self.main_rounds,secondary_rounds=self.secondary_rounds)
        if self.heading and self.visible and 0 <= now-self.heading[0] <= MAX_SYNC_AGE:
            report['heading_deg'] = round(self.heading[1],3)
            report['heading_age_s'] = round(now-self.heading[0],3)
        if self.ambiguous:
            report['unconfirmed_mount_layout'] = True
        return report
