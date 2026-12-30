"""Local weapon opportunities during a continuous knife-destroyer approach.

A route can continue past a ship while its aft tubes still have a shot. The
choice here is a proposal. Only a fresh view can authorize a single click.
"""
from dataclasses import dataclass, replace
from math import sqrt

from .knife_damage import estimate, maneuver_room
from .knife_fire import (AIM_ERROR, MAX_DISTANCE, PIVOT, _parallax, _window, path_clear,
                         close_pass_target, guarded_reach)
from .knife_geometry import KNOT, centre, difference, nominal_ray, origin, RELEASE_DELAY, unit


def next_crossing(kit,own,targets,inventory,racks,water):
    """Train a bank for an imminent local pass even during a route handoff.

    This constant-course estimate is a view hint. A current weapon sight
    must still find the armed intersection and check the complete fan.
    """
    velocity=unit(own.heading_deg-own.course_slip_deg)*(own.speed_knots*KNOT)
    choices=[]
    for target in targets:
        if not target.tracked or target.heading is None:
            continue
        delta=target.pos-centre(own)
        if delta.norm()>5.:
            continue
        v=velocity-target.velocity
        vv=v.dot(v)
        rv=delta.dot(v)
        d2=delta.dot(delta)-MAX_DISTANCE**2
        if rv<=0. or vv<=1.e-6 or rv*rv<vv*d2:
            continue
        entry=max(0.,d2/(rv+sqrt(rv*rv-vv*d2)))
        if entry>5.:
            continue
        ray,_=nominal_ray(target,centre(own),kit,water)
        if not ray:
            continue
        relative=difference(ray[0],own.heading_deg)
        ready=[r for r in racks if r.ready and r.key in inventory.ready
               and r.bears(relative,AIM_ERROR)]
        if ready:
            wait=max(abs(difference(ray[0],r.yaw))/r.dps for r in ready)
            choices.append((max(entry,wait),target.id,ready[0].side))
    return min(choices,default=None)


@dataclass(frozen=True)
class Opportunity:
    target: object
    side: int
    coverage: int
    mounts: int
    predicted_time: float
    useful_damage: float
    adjustment_s: float
    score: float
    full_pattern: bool = False

    def report(self):
        return dict(id=self.target.id,side=self.side,lanes=self.coverage,
                    groups=self.mounts,impact_s=round(self.predicted_time,3),
                    slew_s=round(self.adjustment_s,3),useful=round(self.useful_damage),
                    efficiency=round(self.score,2),fullPattern=self.full_pattern)


def remaining_bank(inventory,racks):
    """Only the remaining bank after an observed discharge can prolong a pass."""
    sides=inventory.sides(racks)
    if len(sides)!=1 or inventory.ram or not inventory.spent or len(racks)!=4:
        return None
    side,=sides
    return side if all(r.key in inventory.spent for r in racks if r.side!=side) else None


def opening_bank(kit,own,path,targets,inventory,racks,water,friends,now):
    """A turn can carry a receding ship into the aft arc of the loaded bank.

    Trace only the existing water-checked helm. This is a pre-aim hint,
    never a click, a change of route or a waiver for another hull.
    """
    side=remaining_bank(inventory,racks)
    if not side or inventory.pending:return None
    active=[r for r in racks if r.ready and r.key in inventory.ready and r.side==side]
    choices=[]
    for q in targets:
        delta=q.pos-centre(own)
        if (not close_pass_target(q) or inventory.covered(q,now)
                or not .01<delta.norm()<=5. or delta.dot(unit(own.heading_deg))>=0.):
            continue
        # Include a HUD frame and a slot transition. Use the yaw of the
        # mount relative to the turning deck, not just its world bearing.
        for i,(x,n,h) in enumerate(path[:14],1):
            t=i*.5
            predicted=replace(q,pos=q.at(t),heading=(q.heading+q.turn*t)%360.,
                              velocity=q.velocity.rotated(q.turn*t))
            pose=replace(own,x=float(x),north=float(n),heading_deg=float(h))
            ray,_=nominal_ray(predicted,centre(pose),kit,water)
            if not ray:continue
            relative=difference(ray[0],pose.heading_deg)
            arc=[r for r in active if r.bears(relative,AIM_ERROR)]
            if not arc:continue
            train=max(abs(relative-difference(r.yaw,own.heading_deg))/r.dps for r in arc)
            if t<train+.52:continue
            group=opportunities(kit,pose,[predicted],inventory,racks,water,
                                [(p+v*t,v,size) for p,v,size in friends],now,q.id)
            if not group or not group[0].full_pattern:continue
            if t>train+2.:break
            choices.append((t,-group[0].useful_damage,q.id,side))
            break
    if not choices:return None
    t,_,key,side=min(choices)
    return t,key,side


def opportunities(kit,pose,targets,inventory,racks,water,friends,now,preferred=None):
    """Score currently reachable intercept bearings, independently of the helm.

    The launch heading, not the side of the marker or a previous pass,
    selects the deck bank. Egress and stern crossings are eligible. A
    moving hull can lose this eligibility on the very next observation.
    """
    result=[]
    available=[r for r in racks if r.ready and r.key in inventory.ready]
    if inventory.ram or not available:
        return result
    last=remaining_bank(inventory,racks)
    for target in targets:
        distance=(target.pos-centre(pose)).norm()
        adaptive=bool(last and close_pass_target(target) and distance<=min(5.,kit.reach))
        if (not target.tracked or target.heading is None or target.hp==0 or
                inventory.covered(target,now) or
                (not adaptive and distance>MAX_DISTANCE+PIVOT*.22)):
            continue
        ray,_=nominal_ray(target,centre(pose),kit,water)
        if not ray:
            continue
        bearing,flight=ray
        relative=difference(bearing,pose.heading_deg)
        tubes=[r for r in available if r.bears(relative,AIM_ERROR)]
        if not tubes:
            continue
        # Nominal waterline coverage for ranking only. The fast sight
        # measures actual parallax on both bores just before the shot.
        # Aim each tube from its own installation. A finite-distance
        # reference is sufficient for comparison, never for permission.
        offsets=_parallax(tubes,bearing,pose.heading_deg,1.5)
        window=_window(kit,tubes,pose,target,offsets,bearing)
        if window is None:
            continue
        aim=(bearing+window.centreline)%360.
        impacts=[estimate(kit,r,pose,target,aim+bias,now)for r,bias in zip(tubes,offsets)]
        supported=bool(adaptive and window.rank[2]==3 and
                       all(p and 0.<p.protected_reach<=kit.reach for p in impacts))
        if distance>MAX_DISTANCE+PIVOT*.22 and not supported:
            continue
        if not all(path_clear(water,origin(pose,r.offset),aim+bias,max(r.fan)/2+AIM_ERROR,
                              guarded_reach(kit,target,flight,hit),kit.speed,friends,RELEASE_DELAY,kit.reach)
                   for r,bias,hit in zip(tubes,offsets,impacts)):
            continue
        slew=max(abs(difference(aim,r.yaw))/r.dps for r in tubes)
        # An opening marker at the edge is not a firing opportunity if
        # it will leave the envelope before this bank could train onto it.
        course=unit(pose.heading_deg-pose.course_slip_deg)
        velocity=course*(pose.speed_knots*KNOT)
        delay=slew+(.5 if target.id!=preferred else 0.)
        at_ready=target.at(delay)-centre(pose)-velocity*delay
        if (not supported and target.id!=preferred and at_ready.norm()>MAX_DISTANCE and
                at_ready.norm()>(target.pos-centre(pose)).norm()):
            continue
        arrivals=flight+RELEASE_DELAY
        room=maneuver_room(target,arrivals)
        # A hull can change track during the run. For the same damage,
        # favour the shorter, less escapable pattern with a trained bank.
        aspect=abs(unit(target.heading).dot(unit(aim+90.)))
        width=target.beam+target.length*aspect
        support=width/(width+room)
        # One click does not identify which tube will be selected. Only
        # reserve the next one if *either* first launcher could finish.
        groups=len(tubes)
        if target.hp and all(p and p.reserve>=target.hp for p in impacts):
            groups=1
        damage=sum(sorted((p.low+p.high)*.5 if p else 0. for p in impacts)[:groups])
        if damage<=0.:
            damage=kit.nominal_damage*window.coverage
        useful=min(target.hp if target.hp is not None else damage,damage*support)
        # Keeping a valid existing lock saves the full HUD round trip.
        due=slew+arrivals+(.5 if target.id!=preferred else 0.)
        result.append(Opportunity(target,tubes[0].side,window.coverage,groups,
                                  arrivals,useful,slew,useful/due,supported))
    return sorted(result,key=lambda p:(-p.score,p.adjustment_s,p.target.id))
