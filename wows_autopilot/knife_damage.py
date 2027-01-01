"""Local, build-bound torpedo waterline and direct-damage estimates.

All positions are game kilometres. A hit-section classification is a
geometric proxy, not a server receipt. No flooding is credited in advance.
"""
from .client_data import profile as client_profile
from dataclasses import dataclass
from functools import lru_cache
import json
from math import radians

from .fleet_motion import live_catalogue as catalogue
from .knife_geometry import XY, unit, origin, contact_ray


@lru_cache(maxsize=1)
def _cards():
    doc=json.loads(client_profile.fleet_asset('knife-targets.json').read_bytes())
    if (doc['schema']!=1 or doc['build']!=client_profile.build() or
            doc['source_sha256']!=catalogue()['source_sha256']):
        raise ValueError('unbound torpedo protection data')
    return doc['ships']


@lru_cache(maxsize=1024)
def hull_profile(parameter):
    card=_cards().get(str(parameter),{})
    data=card.get('profile')
    if not data:
        return card,(),None
    side=tuple(XY(x/10000.,z/1000.) for z,x in data)
    outline=side+tuple(XY(-v.x,v.north)for v in reversed(side))
    # We know the waterplane and centre hit coefficient, but not the
    # exact server hitbox boundaries. Use the broad part for a centre
    # hypothesis and charge end hits to separate, finite compartments.
    widest=max(p.x for p in side)
    stations=[v.north for v in side if v.x>=.8*widest]
    return card,outline,(min(stations),max(stations))


@lru_cache(maxsize=1024)
def turn_limits(parameter):
    ship=catalogue()['ships'].get(str(parameter),{})
    hulls=[h['fields'] for h in ship.get('hull',{}).values()]
    if not hulls:
        return None
    radius=min(h['turningRadius'] for h in hulls)/1000.
    shift=min(h['rudderTime'] for h in hulls)/1.305
    return (radius,shift) if radius>0. and shift>0. else None


def maneuver_room(target,seconds):
    """Lateral departure from a constant course after a ramp to full helm.

    This is the scale of a possible correction, not an observed enemy input.
    """
    limits=turn_limits(target.parameter)
    if not limits:
        return target.velocity.norm()*seconds
    radius,shift=limits
    acceleration=target.velocity.dot(target.velocity)/radius
    t=max(0.,seconds)
    integral=(t**3/(6.*shift) if t<shift else .5*t*t-.5*t*shift+shift**2/6.)
    return min(target.velocity.norm()*t,acceleration*integral)


def _entry(outline,point,velocity):
    """First boundary along the relative ray, and transverse miss margin."""
    speed=velocity.norm()
    if speed<1.e-6:
        return None
    along=velocity*(1./speed)
    normal=XY(along.north,-along.x)
    side=point.dot(normal)
    stations=[p.dot(normal)-side for p in outline]
    gap=min(max(stations),-min(stations))
    if gap<=0.:
        return None
    first=None
    for i,b in enumerate(stations):
        a=stations[i-1]
        if (a<0.)==(b<0.):
            continue
        corner=outline[i-1]+(outline[i]-outline[i-1])*(a/(a-b))
        dt=(corner-point).dot(along)/speed
        if first is None or dt<first[0]:
            first=dt,corner.north,gap
    return first


def conditional_damage(kit,target,sections):
    """Per-hit low and high damage IF the specified hull zones are struck.

    Compare fresh compartments to a scenario in which prior missing HP
    already went into those compartments. Sequential hits share the same
    pool. The middle coefficient is stored directly in floodNodes, not a
    percentage of the already reduced port number.
    """
    card=hull_profile(target.parameter)[0]
    lost=max(0.,target.max_hp-target.hp) if target.max_hp and target.hp else float('inf')
    pool={p:[max(0.,card[p][0]-lost),float(card[p][0])] for p in ('Hull','Bow','St') if p in card}
    result=[]
    for section in sections:
        floor=kit.nominal_damage*.10
        if section=='centre' and 'centre' in card:
            lo,hi=card['centre']
            if target.kind=='Destroyer':
                lo=hi=.33
            low=kit.alpha*lo
            high=min(kit.nominal_damage,kit.alpha*hi+kit.splash)
        elif section in ('Bow','St') and section in pool and 'Hull' in pool:
            taken=[0.,0.]
            for part in ('Hull',section):
                for j in (0,1):
                    value=min(pool[part][j],kit.alpha*card[part][1])
                    pool[part][j]-=value
                    taken[j]+=value
            low=max(floor,taken[0])
            high=min(kit.nominal_damage,max(floor,taken[1]+kit.splash))
        else:
            low,high=0.,float(kit.nominal_damage)
        result.append((low,high))
    return tuple(result)


@dataclass(frozen=True)
class Flight:
    target: int
    parameter: int
    until: float
    contact: XY
    margin: float
    sections: tuple
    low: float
    high: float
    reserve: float
    exposure: float
    # Conservative conditional damage of the lanes with positive
    # manoeuvre and measurement margin. Unlike in-flight credit this
    # does not sacrifice an additional hit for an unobserved miss.
    supported: float = 0.
    # Distance to the last predicted waterline contact, including uncertainty.
    # Zero when any one of the torpedoes lacks a robust intersection.
    protected_reach: float = 0.

    def credit(self,target,now):
        if (not target.tracked or (self.target,self.parameter)!=(target.id,target.parameter)
                or now>=self.until or self.margin<=0.):
            return 0.
        # Re-evaluate after each new observation. A course change, a
        # repurposed UI id or passage of the hit time cancels the hold.
        return self.reserve if (target.at(self.until-now)-self.contact).norm()<self.margin else 0.

    def summary(self):
        return dict(predicted_contacts=len(self.sections),zones=list(self.sections),
                    direct_if_hit=[round(self.low),round(self.high)],credited=round(self.reserve),
                    supported_if_hit=round(self.supported),
                    arrival=self.until,room_m=round(self.exposure*1000,1),
                    margin_m=round(self.margin*1000,1),observed_damage=False)


def estimate(kit,rack,pose,target,yaw,now):
    """Trace the staggered lanes against the moving waterline."""
    from .knife_fire import AIM_ERROR,timing,tube_pattern
    _,outline,mid=hull_profile(target.parameter)
    if not outline or target.heading is None:
        return None
    start=origin(pose,rack.offset)
    impacts=[]
    for i in range(rack.barrels):
        at,uncertainty=timing(kit,rack,i)
        spread,shift=tube_pattern(kit,rack,i)
        angle=yaw+spread
        offset=start+unit(angle+90.)*shift
        ray=contact_ray(target,offset,at,kit.speed)
        if not ray:
            continue
        dt=ray[1]
        torpedo=unit(angle)*kit.speed
        # Re-linearize at the actual first intersection for a turning target.
        for _ in range(2):
            eta=at+dt
            yaw_at=target.heading+target.turn*eta
            delta=(offset+torpedo*dt-target.at(eta)).rotated(-yaw_at)
            velocity=(torpedo-target.velocity.rotated(target.turn*eta)).rotated(-yaw_at)
            hit=_entry(outline,delta,velocity)
            if not hit:
                break
            change,station,gap=hit
            dt+=change
        if not hit or not kit.arm+uncertainty<dt<kit.reach/kit.speed-uncertainty:
            continue
        eta=at+dt
        section='Bow' if station>mid[1] else 'St' if station<mid[0] else 'centre'
        room=maneuver_room(target,eta)
        tolerance=.0065+dt*kit.speed*radians(AIM_ERROR)+target.velocity.norm()*uncertainty
        approach=kit.speed-target.velocity.norm()
        reach=dt*kit.speed+(room+tolerance)*kit.speed/approach if approach>0 else float('inf')
        impacts.append((eta,section,gap-room-tolerance,room,reach))
    if not impacts:
        return None
    impacts.sort()
    sections=tuple(i[1] for i in impacts)
    damage=conditional_damage(kit,target,sections)
    # Leave the most valuable lane out of the credit. In a single-lane
    # estimate there is no basis for suppressing the next launcher.
    sure=[(d[0],i[2])for i,d in zip(impacts,damage) if i[2]>0.]
    supported=sum(d for d,_ in sure)
    credit=supported-max((d for d,_ in sure),default=0.)
    margin=min((gap for _,gap in sure),default=0.)
    first=impacts[0][0]
    return Flight(target.id,target.parameter,now+first,target.at(first),margin,sections,
                  sum(d[0]for d in damage),sum(d[1]for d in damage),credit,
                  max(i[3]for i in impacts),supported,
                  max(i[4]for i in impacts) if len(sure)==rack.barrels and len(impacts)==rack.barrels else 0.)
