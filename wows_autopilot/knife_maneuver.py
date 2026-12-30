"""Short, reversible course alternatives for a moving knife pass.

Compare useful damage in time, not 'one target per side'. There is no
permission to fire, waive traffic checks or fake a reload in this module.
"""
from dataclasses import dataclass, replace
from math import hypot, radians, sin
import numpy as np

from .control_rollout import Controls
from .knife_damage import conditional_damage, estimate, maneuver_room
from .knife_fire import MAX_DISTANCE, AIM_ERROR, _window, _parallax, path_clear
from .knife_geometry import KNOT, centre, difference, unit, origin, contact_ray, RELEASE_DELAY
from .knife_motion import HelmResponse
from .knife_navigation import _detent, traffic_geometry, traffic_gap
from .terrain_field import capsule_clearance


@dataclass(frozen=True)
class Program:
    helm: int
    gear: int
    reverse_at: float
    release_at: float

    def command(self,t):
        if t<self.reverse_at:
            return Controls(self.gear,self.helm)
        if t<self.release_at:
            return Controls(4,-2 if self.helm>0 else 2)
        return Controls(4,0)


@dataclass(frozen=True)
class Pass:
    program: Program
    first: Controls
    positions: tuple
    windows: tuple
    damage: float
    score: float
    until: float

    def report(self):
        return dict(helm=self.program.helm,gear=self.program.gear,
                    reverseAt=self.program.reverse_at,releaseAt=self.program.release_at,
                    windows=[dict(at=t,side=side,group=key,hits=n,arrival=round(due,2))
                             for t,side,key,n,due in self.windows],
                    estimatedDamage=round(self.damage),utility=round(self.score,2))


def trajectory(model,own,current,program,elapsed=0.,cache=None,steps=32):
    """Both latched axes advance from actual observations, one detent at a time."""
    pose=own
    gear,helm=current.telegraph,current.rudder
    path=[]
    prefix=()
    for step in range(steps):
        cmd=program.command(elapsed+step*.5)
        gear=_detent(gear,cmd.telegraph)
        helm=_detent(helm,cmd.rudder)
        prefix+=((gear,helm),)
        if cache is not None and prefix in cache:
            pose=cache[prefix]
        else:
            if step==0:
                pose=model.advance(pose,current,.25)
            pose=model.advance(pose,Controls(gear,helm),.25 if step==0 else .5)
            if cache is not None:
                cache[prefix]=pose
        path.append(pose)
    return tuple(path)


def _reflected(path,own):
    """Exact symmetry of HelmResponse from a straight, centred start only."""
    pivot=centre(own)
    right=unit(own.heading_deg+90.)
    result=[]
    for p in path:
        location=centre(p)
        mirror=location-right*(2.*(location-pivot).dot(right))
        result.append(replace(p,x=mirror.x,north=mirror.north,
                              heading_deg=(2.*own.heading_deg-p.heading_deg)%360.,
                              rudder_fraction=-p.rudder_fraction,
                              yaw_rate_deg_s=-p.yaw_rate_deg_s,
                              course_slip_deg=-p.course_slip_deg))
    return tuple(result)


def _nearby_plan(model,own,q):
    """Explore a swap only when there is time for a second bank before the pass."""
    rel=q.pos-centre(own)
    closing=unit(own.heading_deg-own.course_slip_deg)*(own.speed_knots*KNOT)-q.velocity
    approach=closing.dot(unit(own.heading_deg))
    if approach<=0. or rel.dot(unit(own.heading_deg))<=0.:
        return ()
    until=rel.dot(unit(own.heading_deg))/approach
    miss=(rel-closing*until).norm()
    if miss>MAX_DISTANCE or until>16.+MAX_DISTANCE/approach or until<2.:
        return ()
    # Compare opening either side from the actual heading. The time of
    # reversal depends on the intercept, not on a named hull or a map.
    entry=max(0.,(rel.norm()-MAX_DISTANCE)/max(.01,closing.norm()))
    if entry>12.:
        return ()
    rate=max(.1,model.parameters.rudder_rate_per_second)
    half_helm=.5/rate
    pivot=max(1.,min(11.,entry+1.))
    options=[Program(0,4,0.,0.)]
    for sign in (-1,1):
        for t in sorted({max(.5,round((pivot+offset)*2.)/2.)
                         for offset in (-half_helm,0.,half_helm)}):
            # A two-sided pass reverses the wheel while the first fan
            # trains. Reapply power immediately when the wheel reverses.
            # A coast command is only a deceleration phase. Reject any
            # path that actually loses steerage or reverses.
            for gear in (4,2,0):
                options.append(Program(sign*2,gear,t,24.))
    return options


def _evaluate(kit,own,q,racks,water,friends,program,path,now,other_opportunity):
    """Predict actual authorised windows, not a theoretical change of side."""
    unused={r.key:r for r in racks}
    prior=None
    hits=[]
    total=0.
    last=-10.
    size=0.
    zones=()
    for j,pose in enumerate(path):
        t=(j+1)*.5
        if not unused:
            break
        future=replace(q,pos=q.at(t),velocity=q.velocity.rotated(q.turn*t),
                       heading=(q.heading+q.turn*t)%360.)
        relative=future.pos-centre(pose)
        if relative.norm()>MAX_DISTANCE:
            continue
        ray=contact_ray(future,centre(pose),RELEASE_DELAY,kit.speed)
        if not ray or not kit.arm<ray[1]<kit.reach/kit.speed:
            continue
        angle=difference(ray[0],pose.heading_deg)
        active=[r for r in unused.values() if r.bears(angle,AIM_ERROR)]
        if not active:
            continue
        side=active[0].side
        if prior is not None and prior[0]!=side:
            # Allow a new whole-frame focus, the view transfer, and
            # movement of the remaining bank from its forward stop.
            transfer=max(abs(difference(angle,prior[1]))/100.,
                         max((abs(angle)-r.sector[0])/r.dps for r in active))
            if t-last<.5+transfer:
                continue
        elif prior is None and t<max(abs(difference(ray[0],r.yaw))/r.dps for r in active):
            continue
        # Cheap geometric screen before solving the individual lanes.
        beam=abs(unit(future.heading).dot(unit(ray[0]+90.)))
        span=beam*q.length+q.beam
        if span<radians(active[0].fan[0]/3.)*ray[1]*kit.speed:
            continue
        biases=_parallax(active,ray[0],pose.heading_deg,1.5)
        window=_window(kit,active,pose,future,biases,ray[0])
        if not window or window.coverage!=3:
            continue
        estimates=[]
        for rack,offset in zip(active,biases):
            bore=ray[0]+window.centreline+offset
            if (not rack.bears(difference(bore,pose.heading_deg),AIM_ERROR) or
                    not path_clear(water,origin(pose,rack.offset),bore,max(rack.fan)/2+AIM_ERROR,
                        min(kit.reach,ray[1]*kit.speed+q.length+.085),kit.speed,
                        friends,t+RELEASE_DELAY,kit.reach)):
                break
            impact=estimate(kit,rack,pose,future,bore,now+t)
            if impact is None or len(impact.sections)!=3:
                break
            estimates.append(impact)
        if len(estimates)!=len(active):
            continue
        # The client may use either rack. Use the less favourable
        # estimate, then reassess the actual remaining racks on receipt.
        impact=min(estimates,key=lambda f:f.low+f.high)
        charges=conditional_damage(kit,q,zones+impact.sections)
        value=sum((lo+hi)*.5 for lo,hi in charges[len(zones):])*span/(span+impact.exposure)
        zones+=impact.sections
        useful=min(value,max(0.,q.hp-total))
        total+=useful
        size+=impact.reserve
        due=impact.until-now
        hits.append((t,side,active[0].key,window.coverage,due))
        del unused[active[0].key]
        prior=side,angle
        last=t
        if size>=q.hp or total>=q.hp:
            break
    if not hits:
        return None
    # Speed/displacement costs only matter to the extent they delay the
    # next pass. An expiring forward opportunity can outweigh this swap.
    last=max(record[-1] for record in hits)
    advance=(centre(path[-1])-centre(own)).dot(unit(own.heading_deg))
    loss=max(0.,len(path)*.5-advance/max(.01,own.speed_knots*KNOT))
    spent={r[1] for r in hits}
    next_loss=(other_opportunity+loss if other_opportunity and len(spent)==2 else 0.)
    # Charge the full time until the last useful impact. Summing a rate
    # per hit made a speculative third group look profitable even if it
    # cost a clean early salvo and a lengthy turn back.
    return Pass(program,program.command(0.),path,tuple(hits),total,
                total/(last+next_loss),hits[-1][0])


def _possible_finish(q,inventory,now):
    """Estimate useful damage for deciding whether to turn.

    A salvo that could already finish the target may not justify giving up
    another approach. This never reserves damage or stops a shot. Revoke
    the estimate if the new track has left even the manoeuvre envelope.
    """
    possible=0.
    for hit in inventory.flights:
        if (hit.target,hit.parameter)!=(q.id,q.parameter) or hit.until<=now:
            continue
        width=q.length+hit.exposure
        if width>0. and (hit.contact-q.at(hit.until-now)).norm()<=width:
            possible+=.5*(hit.low+hit.high)*q.length/width
    return possible>=q.hp


def transfer_heading(kit,model,own,control,order,heading,racks,inventory,water,traffic,radius,now,continuing):
    """Compare one early turn with completing the whole first pass on this line.

    The first contact remains the weapon target. Only a new measured
    window can fire. Helm commands still pass through steer and the
    separate execution review. This comparison has no persistent lease.
    """
    from .knife_navigation import helm_for_heading, _turn_path
    follow=order.following
    here=centre(own)
    if (not follow or (inventory.pending and not continuing) or inventory.ram or water.backing is not None
            or not order.target or not order.target.tracked or not order.target.hp
            or own.speed_knots<=0. or order.side!=-follow.side):
        return None
    second=follow.target
    ray=follow.aim-here
    if (ray.norm()<=radius or ray.dot(unit(own.heading_deg))<=0. or
            not water.clear(here,follow.aim,radius+.12)):
        return None
    active=[r for r in racks if r.ready and r.key in inventory.ready]
    first=[r for r in active if r.side==order.side]
    if not first or not any(r.side==follow.side for r in active):
        return None
    destination=ray.bearing()
    if abs(difference(destination,heading))<=1.:
        return None
    friends=[(p,v,s) for _,p,v,s,a in traffic if a]
    def predict(course):
        helm,_=helm_for_heading(model,own,control,course)
        command=Controls(4,helm)
        _,path=_turn_path(model,own,control,command,course)
        poses=tuple(replace(own,x=float(x),north=float(y),heading_deg=float(h)) for x,y,h in path)
        # Use both possible first racks and the same waterline, arming,
        # fan, timing and ally checks as the single-contact evaluator.
        window=_evaluate(kit,own,order.target,first,water,friends,
                         Program(helm,4,16.,16.),poses,now,0.)
        return window,poses
    offer,turn=predict(destination)
    if not offer:
        return None
    prior,straight=predict(heading)
    if prior and len(offer.windows)<len(prior.windows):
        return None
    if not continuing and prior and offer.windows[0][0]>prior.windows[0][0]+.5:
        return None
    # Compare cumulative return through the next gate. At the transfer
    # instant, charge residual heading error and actual progress along the
    # second leg. Do not credit a hypothetical hit as an observed kill.
    horizon=max(offer.until,prior.until if prior else 0.)
    j=min(len(turn)-1,max(0,round(horizon*2)-1))
    speed=model.parameters.propulsion.max_forward*KNOT
    def cost(path):
        pose=path[j]
        remaining=follow.aim-centre(pose)
        angle=radians(abs(difference(remaining.bearing(),pose.heading_deg))) if remaining.norm()>.01 else 0.
        return (remaining.norm()+model.parameters.turning_radius_km*(angle-sin(angle)))/speed
    saved=cost(straight)-cost(turn)
    # A gain smaller than a command/observation cycle is not actionable.
    if not continuing and saved<=.5:
        return None
    value=min(second.hp,3*kit.nominal_damage)
    first_loss=max(0.,prior.damage-offer.damage) if prior else 0.
    if not continuing and first_loss>value*saved/max(.5,follow.eta):
        return None
    return dict(first=order.target.id,following=second.id,bank=order.side,
        course=destination,estimatedGain_s=round(saved,3),
        nextEta_s=round(follow.eta,2),expectedSlots=len(offer.windows),
        entry_s=offer.windows[0][0],normalHeading=heading,resumed=continuing)


def _last_bank_turns(kit,own,q,ready):
    # A fan may open during the turn, well before the tangent of a
    # straight pass. If it already bears, leave the live shot alone.
    ray=contact_ray(q,centre(own),RELEASE_DELAY,kit.speed)
    if not ray or any(r.bears(difference(ray[0],own.heading_deg)) for r in ready):
        return ()
    return (Program(0,4,0.,0.),*(Program(h,g,16.,16.) for h in (-2,2) for g in (4,2)))


class CrossingPlanner:
    def __init__(self):
        self.clear()

    def clear(self):
        self.active=None
        self.audit=None
        self.recheck=None

    def choose(self,kit,model,own,control,q,contacts,racks,inventory,water,traffic,radius,now):
        self.audit=None
        if (not q or not q.tracked or not q.hp or inventory.ram or not inventory.ready
                or water.backing is not None or own.speed_knots<=0.):
            self.clear()
            return None
        ready=[r for r in racks if r.ready and r.key in inventory.ready]
        sides={r.side for r in ready}
        remaining=bool(inventory.spent and len(sides)==1 and
                       (q.pos-centre(own)).norm()<=MAX_DISTANCE)
        centre_damage=conditional_damage(kit,q,['centre']*3)
        if (inventory.covered(q,now)
                or (not remaining and q.hp<=sum(low for low,_ in centre_damage))
                or (remaining and _possible_finish(q,inventory,now)
                    and any(t.id!=q.id and t.tracked for t in contacts))):
            # A new health observation can remove the reason for a
            # multi-bank approach. The current sight can still fire.
            self.clear()
            return None
        if self.active:
            start,prior,plan=self.active
            elapsed=now-start
            expected=prior.at(elapsed)
            if ((q.id,q.parameter)==(prior.id,prior.parameter) and 0<=elapsed<=plan.until+.5
                    and (q.pos-expected).norm()<min(.35,q.length+.14)
                    and abs(difference(q.heading,prior.heading+prior.turn*elapsed))<12.
                    and any(r.key in inventory.ready and r.side==v[1]
                            for v in plan.windows if v[0]+.5>=elapsed for r in racks)):
                path=trajectory(model,own,control,plan.program,elapsed)
                self.audit=dict(plan.report(),elapsed=round(elapsed,2),resumed=True)
                return replace(plan,first=plan.program.command(elapsed),positions=path)
            self.active=None
        if inventory.pending or (not remaining and len(sides)<2):
            return None
        programs=_last_bank_turns(kit,own,q,ready) if remaining else _nearby_plan(model,own,q)
        if not programs:
            return None
        if self.recheck:
            epoch,target=self.recheck
            if (target.id==q.id and 0<=now-epoch<1.25 and
                    (target.at(now-epoch)-q.pos).norm()<.12):
                return None
        self.recheck=now,q
        forward=unit(own.heading_deg)
        # Pricing a second distinct attack keeps easy staggered contacts
        # ahead of an expensive S-turn to spend the whole deck on one.
        other=0.
        following=[]
        for enemy in contacts:
            if enemy.id==q.id or not enemy.tracked:
                continue
            near=enemy.pos-centre(own)
            closing=own.speed_knots*KNOT-enemy.velocity.dot(forward)
            if closing>0. and near.dot(forward)>0.:
                eta=near.dot(forward)/closing
                lateral=(near+enemy.velocity*eta).dot(forward.rotated(90.))
                if abs(lateral)<MAX_DISTANCE:
                    potential=min(1.,(enemy.hp or q.hp)/(3.*kit.nominal_damage))
                    other=max(other,potential*max(0.,kit.reach/kit.speed-eta))
                    if remaining and eta<=16. and ready[0].side*lateral>0. and enemy.hp:
                        following.append(enemy)
        steps=32 if remaining else 48
        cache={}
        mirrored={}
        symmetric=(type(model) is HelmResponse and not control.rudder
                   and own.rudder_fraction==own.yaw_rate_deg_s==own.course_slip_deg==0.)
        geometry=traffic_geometry(kit.parameter,contacts)
        friends=[(p,v,s) for _,p,v,s,ally in traffic if ally]
        ranked=[]
        follow_on=0.
        for program in programs:
            if symmetric and program in mirrored:
                states=_reflected(mirrored[program],own)
            else:
                states=trajectory(model,own,control,program,cache=cache,steps=steps)
                if symmetric and program.helm:
                    mirrored[replace(program,helm=-program.helm)]=states
            if min(v.speed_knots for v in states)<=0.:
                continue
            path=np.asarray([(v.x,v.north,v.heading_deg) for v in states])
            if (min(water.distances(path[:,0],path[:,1]))<radius+.09 or
                    min(capsule_clearance(water.field,path-(water.width/2,water.height/2,0.)))<.09):
                continue
            if any(gap<.14 and (ally or traffic_gap(geometry,uid,t,v.x,v.north,v.heading_deg,
                                                   pt,vel,gap)<.14)
                   for uid,pt,vel,size,ally in traffic for i,v in enumerate(states)
                   for t in ((i+1)*.5,)
                   for gap in (hypot(v.x-pt.x-vel.x*t,v.north-pt.north-vel.north*t)-size-radius,)):
                continue
            if following and program==programs[0]:
                for enemy in following:
                    alternative=_evaluate(kit,own,enemy,ready,water,friends,program,states,now,0.)
                    if alternative:
                        follow_on=max(follow_on,alternative.score)
            value=_evaluate(kit,own,q,ready,water,friends,program,states,now,other)
            if value:
                ranked.append(value)
        if not ranked:
            return None
        best=max(ranked,key=lambda p:p.score)
        straight=next((r for r in ranked if r.program==programs[0]),None)
        self.audit=dict(best.report(),candidates=len(ranked),
                        straight=round(straight.score,2) if straight else None)
        if remaining:
            # Do not spend a turn for an opportunity already on this
            # line or at the expense of a better follow-on encounter.
            self.audit['remainingBank']=True
            self.audit['following']=round(follow_on,2)
            if straight or follow_on>=best.score:
                return None
            self.active=(now,q,best)
            return best
        if (len({v[1] for v in best.windows})<2 or
                straight and best.damage<=straight.damage or
                len(best.windows)<=max((len(v.windows) for v in ranked
                                        if len({w[1] for w in v.windows})==1),default=0)):
            return None
        self.active=(now,q,best)
        return replace(best,positions=best.positions[:32])
