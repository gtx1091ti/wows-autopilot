"""Closed-loop contact scoring for fully discharged knife destroyers.

Only a live enemy large hull selected by PassPolicy is eligible. No input,
visibility, inventory or collision exemption is granted in this module.
"""
from collections import deque
from math import hypot, isfinite
from statistics import median

from .control_rollout import Controls
from .fleet_motion import hull_capsule
from .knife_geometry import centre, difference, unit
from .navigation_validation import hull_gap


class ContactMotion:
    """Track a short longitudinal trend without feeding it back to weapons."""
    def __init__(self):
        self.samples = {}

    def update(self, now, targets):
        live = {}
        for target in targets:
            if (not target.tracked or target.heading is None or
                    target.kind not in ('Battleship','AirCarrier','Cruiser')):
                continue
            identity = target.id, target.parameter
            history = self.samples.get(identity, deque(maxlen=32))
            if history and not 0. < now-history[-1][0] <= 1.5:
                history.clear()
            history.append((now,target.velocity.dot(unit(target.heading)),target.heading,target.pos))
            while history and now-history[0][0] > 6.:
                history.popleft()
            live[identity] = history
        self.samples = live

    def acceleration(self,target):
        rows = self.samples.get((target.id,target.parameter))
        if not rows or len(rows)<5 or rows[-1][0]-rows[0][0]<2.5:
            return 0.
        if any(abs(difference(h,target.heading))>6. for _,_,h,_ in rows):
            return 0.
        # A single repeated minimap position must not create a braking
        # order. Require sustained change across both ends of the history.
        span = rows[-1][0]-rows[0][0]
        early = [p for p in rows if p[0] <= rows[0][0]+span/3.]
        late = [p for p in rows if p[0] >= rows[-1][0]-span/3.]
        a,b = (median(s[1]for s in group) for group in (early,late))
        if a*b<=0. or abs(b-a)<.006 or abs(b)>=abs(a):
            return 0.
        dt = median(s[0]for s in late)-median(s[0]for s in early)
        # Minimap fixes repeat at HUD cadence. A slope over a different
        # number of repeated positions can shrink on a constant course.
        # Require independent corroboration by shrinking displacements
        # across distinct marker updates, on the same heading and sign.
        axis = unit(target.heading)
        steps=[]
        last=rows[0][3]
        for t,_,_,point in rows:
            if (point-last).norm()<=.00005:
                continue
            along=(point-last).dot(axis)
            if along*b<=0.:
                return 0.
            steps.append((t,abs(along)))
            last=point
        if len(steps)<5:
            return 0.
        cadence=(steps[-1][0]-steps[0][0])/(len(steps)-1)
        first=median(x for _,x in steps[:2])
        middle=median(x for _,x in steps[2:-2])
        final=median(x for _,x in steps[-2:])
        if (not first>middle>final or (first-final)/cadence<.006
                or not .5*abs(a)<first/cadence<1.5*abs(a)):
            return 0.
        rate=(first-final)/((len(steps)-2)*cadence**2)
        return (-1 if b>0 else 1)*min(rate,abs((b-a)/dt))

    def project(self, target, t, acceleration):
        # Do not extrapolate a turn indefinitely. Blend a measured slowdown
        # with coasting and never predict an unobserved change to reverse.
        arc = min(t,4.)
        p = target.at(arc)+target.velocity.rotated(target.turn*arc)*(t-arc)
        if acceleration:
            axis = unit(target.heading+target.turn*arc)
            speed = target.velocity.dot(unit(target.heading))
            if speed*acceleration<0.:
                braking = min(t,abs(speed/acceleration),6.)
                p += axis*(acceleration*braking*(t-.5*braking))
        return p,(target.heading+target.turn*arc)%360.


def closest_contact(path, samples, own_hull, other_hull):
    """Signed gap of oriented hulls, refining the closest half-second steps."""
    best, when = float('inf'), None
    radius = sum(own_hull)+sum(other_hull)
    previous = None
    for i,((x,n,h),(p,az)) in enumerate(zip(path,samples),1):
        t = i*.5
        gap = hypot(x-p.x,n-p.north)-radius
        if gap < best:
            d = hull_gap(x,n,h,p.x,p.north,az,own_hull,other_hull)
            if d < best:
                best,when = d,t
        if previous and gap < .16:
            xx,nn,hh,last,prior = previous
            for f in (.25,.5,.75):
                mark = last+(p-last)*f
                d = hull_gap(xx+(x-xx)*f,nn+(n-nn)*f,hh+difference(h,hh)*f,
                             mark.x,mark.north,prior+difference(az,prior)*f,own_hull,other_hull)
                stamp = t-.5+.5*f
                if d < best or d==best and stamp<when:
                    best,when = d,stamp
        previous = x,n,h,p,az
    return best,when


def contact_command(tracker,model,own,current,parameter,target,trial,preferred):
    """Score verified forward approaches by their achievable hull clearance."""
    if (not target or not target.tracked or target.heading is None or target.hp==0
            or target.kind not in ('Battleship','Cruiser','AirCarrier')
            or own.speed_knots<=0. or current.telegraph<=0):
        return None
    # Reversing from full helm, the first step still leaves the ship
    # turning away. Don't spend speed on the unconfirmed opposite turn.
    # Once one step reaches neutral, evaluate speed and helm together.
    # Ordinary navigation and avoidance retain both axes throughout.
    if abs(current.rudder)==2 and current.rudder*preferred.rudder<0:
        return None
    delta = target.pos-centre(own)
    speed = model.parameters.km_per_second_per_knot*max(own.speed_knots,model.parameters.propulsion.max_forward)
    home,other = hull_capsule(parameter),hull_capsule(target.parameter)
    if (delta.norm()>16.*(speed+target.velocity.norm())+sum(home)+sum(other) or
            delta.dot(unit(own.heading_deg))<=0.):
        return None
    acceleration = tracker.acceleration(target)
    predicted = [tracker.project(target,t*.5,acceleration) for t in range(1,33)]
    alternate = ([tracker.project(target,t*.5,0.) for t in range(1,33)] if acceleration else None)
    candidates = []
    # A miss costs at least the time needed to move the hull across
    # that gap. Only compare local misses inside one turning envelope;
    # further out the route search still owns the steering decision.
    reach = model.parameters.turning_radius_km
    lateral = max(.005, speed*min(1.,(sum(home)+sum(other))/reach))
    command_sign = (preferred.rudder>0)-(preferred.rudder<0)
    toward = command_sign or ((current.rudder>0)-(current.rudder<0))
    full = 2*toward
    for gear in (4,2,3,1):
        # Search the arc already identified by the intercept. Do not
        # repeatedly integrate turns away from a reachable pass.
        helms = ((preferred.rudder,current.rudder,0,full,toward) if gear==4 else
                 (preferred.rudder,full))
        for rudder in dict.fromkeys(helms):
            c=Controls(gear,rudder)
            # Reaching the bearing of an earlier lead point is not the
            # objective. Compare following that bearing and carrying a
            # turn through it while the target crosses. Both are checked
            # over the full water and traffic horizon, including a miss.
            for carry in ((False,True) if rudder==full and rudder*preferred.rudder>0 else (False,)):
                option=trial(c,carry)
                if not option['safe']:
                    continue
                gap,t = closest_contact(option['path'],predicted,home,other)
                if not isfinite(gap) or gap>sum(other) or (t>=16. and gap>0.):
                    continue
                coast = closest_contact(option['path'],alternate,home,other)[0] if alternate else gap
                changes=max(abs(current.rudder-rudder),abs(current.telegraph-gear))
                # Reward closing inside the hull instead of targeting a
                # tangent. Preserve progress when an overlap already
                # exists and an extra gear change buys no better contact.
                cost = (.03*t + gap/lateral + max(0.,coast)/speed + .05*changes)
                candidates.append((cost, gap, -gear, abs(preferred.rudder-rudder), c, t, coast, carry))
        if any(x[1]<=-min(home[1],other[1]) and x[6]<=0. for x in candidates):
            break
    if not candidates:
        return None
    _,gap,_,_,c,eta,coast,carry=min(candidates,key=lambda x:x[:4])
    return c,dict(id=target.id,eta=eta,minimum_km=round(gap,4),carryTurn=carry,intersects=gap<=0.,
                  coasting_km=round(coast,4),acceleration=round(acceleration,6),
                  alternatives=len(candidates))


def last_bank_turn(model, own, current, preferred, order, kit, racks, inventory, water, traffic):
    """Can an existing inward half-turn preserve a shot and also leave an intercept?

    Predict a follow-up only to compare positions. The half-turn must remain
    safe even if no shot ever fires. This function grants no collision,
    firing or tracking permission and stores no future commands.
    """
    from dataclasses import replace
    from .knife_fire import AIM_ERROR, LAG, MAX_DISTANCE, _intercept_rate, _parallax, _window, path_clear
    from .terrain_field import capsule_clearance
    from .knife_geometry import KNOT, RELEASE_DELAY, contact_ray, origin
    from .knife_navigation import _detent
    q, side = order.target, order.side
    if (order.phase != 'pass' or order.following is not None or side not in (-1,1) or current.rudder != side or
            current.telegraph < 3 or (current.telegraph == 4 and preferred.rudder*side > 0) or
            not q or not q.tracked or not q.hp or q.heading is None or
            q.kind not in ('Battleship','AirCarrier','Cruiser') or inventory.ram or
            not inventory.spent or inventory.disabled or inventory.sides(racks)!={side} or
            not all(r.key in inventory.spent for r in racks if r.side!=side) or
            len(inventory.ready | inventory.spent)!=4 or len(racks)!=4):
        return None
    active = [r for r in racks if r.ready and r.key in inventory.ready]
    if len(active)!=len(inventory.ready) or any(r.side!=side for r in active):
        return None
    forward = unit(own.heading_deg)
    rel = q.pos-centre(own)
    closing = own.speed_knots*KNOT-q.velocity.dot(forward)
    if (own.speed_knots<=0 or rel.dot(forward)<=0 or q.velocity.dot(forward)>=0 or
            rel.norm()>MAX_DISTANCE+closing):
        return None
    friends = [(p,v,r) for _,p,v,r,ally in traffic if ally]
    project = ContactMotion()
    samples = [project.project(q,i*.5,0.) for i in range(1,33)]
    hulls = hull_capsule(kit.parameter),hull_capsule(q.parameter)

    def preview(cmd):
        pose, helm, gear = own,current.rudder,current.telegraph
        path = []
        start = None
        through = None
        last_aim = None
        for i,(p,az) in enumerate(samples,1):
            t = i*.5
            if i==1:
                pose = model.advance(pose,current,.25)
            aiming = through is None or t<=through
            helm = _detent(helm,cmd.rudder if aiming else 2*side)
            gear = _detent(gear,cmd.telegraph if aiming else 2)
            pose = model.advance(pose,Controls(gear,helm),.25 if i==1 else .5)
            path.append((pose.x,pose.north,pose.heading_deg))
            if through is not None:
                continue
            # Compare consecutive full patterns. If readiness slips past
            # the setup horizon leave the existing attack unchanged.
            if t>3.:
                return None
            if (p-centre(pose)).norm()>MAX_DISTANCE:
                continue
            foe = replace(q,pos=p,heading=az,velocity=q.velocity.rotated(q.turn*t))
            ray = contact_ray(foe,centre(pose),RELEASE_DELAY,kit.speed)
            if not ray or not kit.arm<ray[1]<kit.reach/kit.speed:
                return None
            bearing = ray[0]
            bias = _parallax(active,bearing,pose.heading_deg,1.5)
            window = _window(kit,active,pose,foe,bias,bearing)
            if not window or window.rank[2]<3:
                start = None
                continue
            # Check mechanical travel in the hull frame, including the
            # rotation between the two shots. A clear ray alone isn't enough.
            slew = abs(_intercept_rate(kit,pose,foe,bearing,ray[1])-pose.yaw_rate_deg_s)
            angles = {}
            for rack,b in zip(active,bias):
                angle = bearing+window.centreline+b
                relative = difference(angle,pose.heading_deg)
                basis = difference(rack.yaw,own.heading_deg)
                if (slew>=rack.dps or not rack.bears(relative,AIM_ERROR+LAG*slew)
                        or abs(difference(relative,basis))>rack.dps*t
                        or (last_aim and abs(difference(relative,last_aim[rack.key]))>rack.dps*.5)
                        or not path_clear(water,origin(pose,rack.offset),angle,
                          max(rack.fan)/2+AIM_ERROR,min(kit.reach,ray[1]*kit.speed+q.length+.085),
                          kit.speed,friends,t+RELEASE_DELAY,kit.reach)):
                    return None
                angles[rack.key] = relative
            last_aim = angles
            if start is None:
                start = t
            if t-start >= (len(active)-1)*.5:
                through = t+.5
        gap,eta = closest_contact(path,samples,*hulls)
        if gap<=0.:
            coast=[(x-water.width/2,y-water.height/2,h) for x,y,h in path]
            if min(capsule_clearance(water.field,coast))<.09:
                return None
        return start,through,gap,eta

    prior = preview(preferred)
    if prior is None or prior[2]<=0.:
        return None
    for gear in range(current.telegraph,2,-1):
        cmd = Controls(gear,side)
        if cmd==preferred or (inventory.pending and cmd!=current):
            continue
        other = preview(cmd)
        if other and other[0]<=prior[0] and other[2]<=0. and other[3]>other[1]:
            return cmd,dict(id=q.id,side=side,window=other[0],exit=other[1],
                            originalGapKm=round(prior[2],4),projectedGapKm=round(other[2],4))
    return None
