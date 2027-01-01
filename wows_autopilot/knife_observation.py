"""Current, identity-bound rack and vessel measurements. No desktop operations."""
from collections import deque
from dataclasses import dataclass, replace
from functools import lru_cache
import json
from math import degrees

from .fleet_motion import catalogue, hull_capsule, live_catalogue
from .fleet_weapons import ROOT, BUILD, battery, own_id
from .knife_geometry import KNOT, XY, difference, rack_heading, unit
from .knife_policy import Target, Rack
from .ship_identity import KNIFE_SHIPS
from .world_state import number


@lru_cache(maxsize=1)
def evidence():
    data=json.loads((ROOT/'assets/fleet/knife.json').read_bytes())
    if data['build']!=BUILD or data['source_sha256']!=catalogue()['source_sha256'] or data['schema']!=1:
        raise ValueError('invalid knife data source')
    return data


@dataclass(frozen=True)
class Hardware:
    key: str
    side: int
    index: int
    hud: tuple
    offset: XY
    sector: tuple
    dps: float
    fan: tuple
    interval: float
    barrels: int = 3


@dataclass(frozen=True)
class Kit:
    parameter: int
    ammo: int
    weapons: tuple
    speed: float
    reach: float
    arm: float
    nominal_damage: int
    alpha: float
    splash: float


def knife_kit(parameter, equipment, skills):
    if parameter not in KNIFE_SHIPS:
        raise ValueError('not a knife destroyer')
    effects=evidence()['effects']
    data=battery(parameter)
    mounts=data['torpedo']
    axis,beam=hull_capsule(parameter)
    projectile=mounts[0]['projectile']
    velocity=projectile['speed']
    reach=data['torpedo_range_km']
    rotation=1.
    if any(s in skills for s in ('TorpedoSpeed','torpedo_speed')):
        velocity*=effects['TorpedoSpeed']
    for item in equipment:
        changes=effects['equipment'].get(item,{})
        velocity*=changes.get('torpedoSpeedMultiplier',1.)
        reach*=changes.get('torpedoRangeCoefficient',1.)
        rotation*=changes.get('GTRotationSpeed',1.)
    parts=[]
    for i,mount in enumerate(mounts):
        lateral,longitudinal=mount['reference_xy']
        if (mount['projectile']!=projectile or mount['barrels']!=3 or
                mount['side'] not in (-1,1) or mount['side']*lateral<=0):
            raise ValueError('unreviewed tube layout')
        parts.append(Hardware(mount['hardpoint'],mount['side'],i,tuple(mount['position']),
                              XY(lateral*beam,longitudinal*(axis+beam)),tuple(mount['arc']),
                              rotation*mount['rotation'],tuple(mount['angles']),mount['interval_s']))
    if len(parts)!=4 or len({m.hud for m in parts})!=4:
        raise ValueError('ambiguous four-rack motion profile')
    damage=int(projectile['alphaDamage']/3.+projectile['damage'])
    return Kit(parameter,projectile['id'],tuple(parts),velocity*KNOT,reach,
               projectile['armingTime'],damage,projectile['alphaDamage'],projectile['damage'])


def _point(p):
    if not isinstance(p,dict) or not all(number(p.get(k)) for k in ('x','z')):
        raise ValueError('unobserved module position')
    return XY(p['x']*.03,p['z']*.03)


def read_racks(kit, uid, point, map_yaw, ammo, modules, guns):
    """HUD positions identify tubes. Deck coordinates validate side and longitudinal order."""
    if type(uid) is not int or uid<=0 or type(ammo) is not int or ammo!=kit.ammo:
        raise ValueError('unbound knife ammunition')
    if (not number(map_yaw) or len(kit.weapons) not in (2,4)
            or len(guns)!=len(kit.weapons) or len(modules)!=len(kit.weapons)):
        raise ValueError('incomplete launcher observation')
    mounts=[_point(m.get('position')) for m in modules]
    true_yaw=rack_heading(kit.weapons,mounts,point,map_yaw)
    if true_yaw is None:
        raise ValueError('launcher bases inconsistent with hull')
    measured=[(loc-point).rotated(-true_yaw) for loc in mounts]
    racks=[]
    for spec in kit.weapons:
        found=[g for g in guns if g.get('type')==2 and g.get('index')==spec.index
               and g.get('id')==spec.index*256+2 and all(number(g.get(k)) and
                   abs(g[k]-pos)<.002 for k,pos in zip(('x','y'),spec.hud))]
        indices=[j for j,loc in enumerate(measured) if (loc-spec.offset).norm()<.004]
        if len(found)!=1 or len(indices)!=1:
            raise ValueError('launcher not uniquely bound')
        gun=found[0]
        marker=gun.get('marker') or {}
        aligned=(marker.get('rotated') is True and marker.get('invalid') is False
                 and marker.get('unreachable') is False)
        index=indices[0]
        hp=modules[index].get('currentHP')
        if (not number(hp) or type(gun.get('status')) is not int or not number(gun.get('yaw'))
                or type(gun.get('state')) is not int or not 1<=gun['state']<=12):
            raise ValueError('missing launcher state')
        racks.append(Rack(spec.key,spec.side,gun['state'],hp,gun['status'],degrees(gun['yaw'])%360,
                          aligned,measured[index],spec.sector,spec.dps,spec.fan,spec.interval,spec.barrels))
    return true_yaw,tuple(racks)


def full_racks(frame, kit, own):
    ship=frame.get('own_ship') or {}
    if own_id(frame)!=kit.parameter or ship.get('uiId')!=own.entity_id:
        raise ValueError('wrong deck owner')
    g=frame['components']['global']
    guns=[]
    for row in g.get('gun',[]):
        if row['data'].get('type')!=2:
            continue
        m=[r['data'] for r in g.get('gunTarget',[]) if r['entity_id']==row['entity_id']]
        guns.append(dict(row['data'],marker=m[0] if len(m)==1 else {}))
    ammo=((ship.get('fire_control')or{}).get('selected_ammo_ids')or{}).get('torpedoes')
    return read_racks(kit,own.entity_id,_point(ship.get('position')),own.heading_degrees,
                      ammo,ship.get('torpedo_modules') or [],guns)


@lru_cache(maxsize=1024)
def size(parameter):
    line=evidence()['waterlines'].get(str(parameter))
    if line:
        return line['half_length_m']/1000.,line['half_beam_m']/1000.
    if str(parameter) not in live_catalogue()['ships']:
        return None
    axis,beam=hull_capsule(parameter)
    # Hull dimensions are upper bounds. A smaller amidships patch is used
    # for expected lane count, not a guarantee of the actual collision mesh.
    return .58*(axis+beam),.55*beam


def visible_contacts(world, own):
    others=[]
    for s in world.ships:
        # A depth-charge candidate is independent of the surface sight,
        # even if a future catalogue supplies its waterline dimensions.
        if (s.own or not s.alive or s.kind=='Submarine' or s.team_id==own.team_id or s.hp==0 or
                s.map_xy is None or s.heading_degrees is None):
            continue
        dims=size(s.parameter_id)
        if not dims:
            continue
        pos=XY(s.map_xy[0]*world.map_width_km,(1-s.map_xy[1])*world.map_height_km)
        velocity=None
        if s.map_velocity_xy is not None:
            v=XY(s.map_velocity_xy[0]*world.map_width_km,-s.map_velocity_xy[1]*world.map_height_km)
            if v.norm()<.22:
                velocity=v
        others.append(Target(s.entity_id,s.parameter_id,s.kind,pos,velocity or XY(0.,0.),
                             s.heading_degrees,*dims,tracked=velocity is not None,hp=s.hp,max_hp=s.max_hp))
    return tuple(others)


class ContactHistory:
    """Use only distinct public position updates. A visibility gap starts a new track."""
    def __init__(self, *, navigation=False):
        self.points={}
        self.last_seen={}
        self.navigation=navigation

    def update(self, now, contacts, *, rejected_fixes=()):
        current={}
        result=[]
        for entry in contacts:
            # WorldBuilder already fit a continuous, low-rate map course.
            # Preserve it for navigation rather than differentiating two
            # adjacent changes again. The high-rate weapon sight is separate.
            map_course=entry.velocity if self.navigation and entry.tracked else None
            ident=entry.id,entry.parameter
            q=self.points.get(ident,deque())
            seen=self.last_seen.get(ident)
            if q and (seen is None or now<seen or now-seen>.85 or
                      (entry.pos-q[-1][1]).norm()>.22*(now-q[-1][0])+.08):
                q.clear()
            # The fast projection stream can repeat a single minimap fix
            # for ~0.83 s. Never let a rolling frame count move the start of
            # that plateau, or the apparent speed depends on camera FPS.
            if not q:
                q.append((now,entry.pos,entry.heading,False))
            elif now>q[-1][0] and (entry.pos-q[-1][1]).norm()>.00005:
                q.append((now,entry.pos,entry.heading,True))
            horizon=1.65 if self.navigation else 2.
            # A repeated marker contains no new motion information. Fit
            # the last two seconds at the newest fix, then age that fit.
            # An intermediate camera poll must not change the velocity.
            fit_epoch=now if self.navigation else q[-1][0]
            while len(q)>1 and fit_epoch-q[0][0]>horizon:
                q.popleft()
            current[ident]=q
            # A first sighting can be part-way into a plateau. For a shot
            # require two actual coordinate changes. The low-rate navigation
            # path gets its speed from the common estimator, including
            # a measured stop. Do not hot-start it with a one-frame jump.
            fixes=[(t,p,h) for t,p,h,edge in q if self.navigation or edge]
            if self.navigation and map_course is None:
                result.append(entry)
                continue
            fresh=.56
            if not self.navigation and len(fixes)>=2:
                cadence=(fixes[-1][0]-fixes[0][0])/(len(fixes)-1)
                fresh=max(fresh,min(.88,cadence+.04))
            if len(fixes)>=2 and fixes[-1][0]-fixes[0][0]>.24 and now-fixes[-1][0]<fresh:
                epoch=fixes[-1][0]
                mean=sum(t-epoch for t,p,h in fixes)/len(fixes)
                denom=sum((t-epoch-mean)**2 for t,p,h in fixes)
                x=n=w=0.
                for t,p,h in fixes:
                    k=(t-epoch-mean)/denom
                    x+=(p.x-entry.pos.x)*k
                    n+=(p.north-entry.pos.north)*k
                    w+=difference(h,entry.heading)*k
                v=XY(x,n)
                if not self.navigation and len(fixes)>=3 and abs(w)<1.:
                    # A slope is an average over the observation interval.
                    # Recover the terminal longitudinal speed of a gently
                    # accelerating hull. Do not extrapolate a rudder order.
                    ta,a,_=fixes[0]
                    tb,b,_=fixes[len(fixes)//2]
                    tc,c,_=fixes[-1]
                    if min(tb-ta,tc-tb)>.55:
                        axis=unit(entry.heading)
                        early=(b-a).dot(axis)/(tb-ta)
                        late=(c-b).dot(axis)/(tc-tb)
                        if early*late>0. and abs(late-early)<.15*abs(late):
                            v=v+axis*((late-early)*.5)
                if (map_course is not None or v.norm()<=.21) and abs(w)<20:
                    if self.navigation:
                        # Preserve the exact pose used by the traffic guard.
                        # Only the sight has the timestamp of the real fix.
                        entry=replace(entry,turn=w)
                    else:
                        entry=replace(entry,velocity=v,turn=w,tracked=True,
                                      pos=entry.pos+v*(now-epoch),heading=(entry.heading+w*(now-epoch))%360)
            result.append(entry)
        # Both sensors still see the same hull, but one marker changed
        # before its range or full-frame partner. A rejected sample never
        # updates the fit, extends its age, or contributes a visible aim.
        # Any actual disappearance drops the track immediately.
        stamps=dict.fromkeys(current,now)
        if not self.navigation:
            for ident in rejected_fixes:
                stamp=self.last_seen.get(ident)
                if ident not in current and stamp is not None and 0<now-stamp<=.85:
                    current[ident]=self.points[ident]
                    stamps[ident]=stamp
        self.points=current
        self.last_seen=stamps
        return tuple(result)
