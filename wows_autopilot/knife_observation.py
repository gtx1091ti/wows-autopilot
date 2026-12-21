"""Current, identity-bound rack and vessel measurements. No desktop operations."""
from collections import deque
from dataclasses import dataclass, replace
from functools import lru_cache
import json
from math import degrees

from .fleet_motion import catalogue, hull_capsule
from .fleet_weapons import ROOT, BUILD, battery, own_id
from .knife_geometry import KNOT, XY, difference, rack_heading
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


@dataclass(frozen=True)
class Kit:
    parameter: int
    ammo: int
    weapons: tuple
    speed: float
    reach: float
    arm: float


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
    return Kit(parameter,projectile['id'],tuple(parts),velocity*KNOT,reach,projectile['armingTime'])


def _point(p):
    if not isinstance(p,dict) or not all(number(p.get(k)) for k in ('x','z')):
        raise ValueError('unobserved module position')
    return XY(p['x']*.03,p['z']*.03)


def read_racks(kit, uid, point, map_yaw, ammo, modules, guns):
    """HUD positions identify tubes. Deck coordinates validate side and longitudinal order."""
    if type(uid) is not int or uid<=0 or type(ammo) is not int or ammo!=kit.ammo:
        raise ValueError('unbound knife ammunition')
    if not number(map_yaw) or len(guns)!=4 or len(modules)!=4:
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
                          aligned,measured[index],spec.sector,spec.dps,spec.fan,spec.interval))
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
    if str(parameter) not in catalogue()['ships']:
        return None
    axis,beam=hull_capsule(parameter)
    # Hull dimensions are upper bounds. A smaller amidships patch is used
    # for expected lane count, not a guarantee of the actual collision mesh.
    return .58*(axis+beam),.55*beam


def visible_contacts(world, own):
    others=[]
    for s in world.ships:
        if (s.own or not s.alive or s.team_id==own.team_id or s.hp==0 or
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
                             s.heading_degrees,*dims,tracked=velocity is not None))
    return tuple(others)


class ContactHistory:
    """Use only distinct public position updates. A visibility gap starts a new track."""
    def __init__(self):
        self.points={}

    def update(self, now, contacts):
        current={}
        result=[]
        for entry in contacts:
            ident=entry.id,entry.parameter
            q=self.points.get(ident,deque(maxlen=80))
            if q and (now<q[-1][0] or now-q[-1][0]>.85 or
                      (entry.pos-q[-1][1]).norm()>.22*(now-q[-1][0])+.08):
                q.clear()
            if not q or now>q[-1][0]:
                q.append((now,entry.pos,entry.heading))
            while len(q)>1 and now-q[0][0]>1.65:
                q.popleft()
            current[ident]=q
            # A first plateau may have begun before the oldest retained frame.
            fixes=[]
            for t,p,h in q:
                if not fixes or (p-fixes[-1][1]).norm()>.00005:
                    fixes.append((t,p,h))
            if len(fixes)>=4:
                fixes=fixes[1:]
            if len(fixes)>=2 and fixes[-1][0]-fixes[0][0]>.24 and now-fixes[-1][0]<.56:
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
                if v.norm()<=.21 and abs(w)<20:
                    entry=replace(entry,velocity=v,turn=w,tracked=True,
                                  pos=entry.pos+v*(now-epoch),heading=(entry.heading+w*(now-epoch))%360)
            result.append(entry)
        self.points=current
        return tuple(result)
