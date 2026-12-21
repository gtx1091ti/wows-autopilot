"""Open-water intercepts and shortest safe water corridors for knife destroyers."""
from heapq import heappop, heappush
from math import atan2, ceil, degrees, hypot

import numpy as np
from scipy.ndimage import map_coordinates

from .control_rollout import Controls
from .fleet_motion import hull_capsule
from .knife_geometry import XY, centre, difference, unit

# The field is the very same verified shoreline the execution guard uses.
# All public coordinates in this module use SW origin and north-positive km.
class Water:
    def __init__(self, field):
        self.field=field
        self.width,self.height=field.width,field.height
        self.cache=None

    def distances(self, x, north):
        f=self.field
        halfw,halfh=self.width/2,self.height/2
        values=map_coordinates(f.field,[(f.n0+halfh-north)/f.dn,(x-halfw-f.x0)/f.dx],
                               order=1,mode='nearest',prefilter=False)
        return np.minimum(values,np.minimum(halfw-np.abs(x-halfw),halfh-np.abs(north-halfh)))

    def clear(self, start, end, pad, *, fan=0.):
        delta=end-start
        distance=delta.norm()
        n=max(1,ceil(distance/.05))
        ratio=np.linspace(0.,1.,n+1)
        values=self.distances(start.x+delta.x*ratio,start.north+delta.north*ratio)
        # A point between samples can be closer to land by half a step.
        return bool(np.all(values>pad+(1+fan)*distance/(2*n)+ratio*distance*fan))

    def waypoint(self, start, goal, radius):
        margin=radius+.12
        if self.clear(start,goal,margin):
            self.cache=None
            return goal
        if self.cache:
            old,route=self.cache
            if (old-goal).norm()<.6:
                for point in reversed(route):
                    if (point-start).norm()>.42 and self.clear(start,point,margin):
                        return point
        # A cell must also cover the longest half-diagonal of its outgoing
        # edge. This prevents a diagonal shortcut through a small island.
        stride=.22
        xs=np.arange(stride/2,self.width,stride)
        ys=np.arange(stride/2,self.height,stride)
        X,Y=np.meshgrid(xs,ys)
        wet=self.distances(X,Y)>margin+.71*stride
        if not wet.any():
            return None
        score=np.where(wet,(X-start.x)**2+(Y-start.north)**2,np.inf)
        root=np.unravel_index(int(np.argmin(score)),score.shape)
        if score[root]>1.2**2:
            return None
        def pos(i):
            return XY(float(xs[i[1]]),float(ys[i[0]]))
        end=np.unravel_index(np.argmin(np.where(wet,(X-goal.x)**2+(Y-goal.north)**2,np.inf)),X.shape)
        def remaining(i):
            return hypot(end[0]-i[0],end[1]-i[1])
        frontier=[(remaining(root),0.,root)]
        previous={root:None}
        cost={root:0.}
        best=root
        while frontier and len(previous)<16000:
            _,used,here=heappop(frontier)
            if cost[here]!=used:
                continue
            if remaining(here)<remaining(best):
                best=here
            if here==end:
                break
            for j in (-1,0,1):
                for l in (-1,0,1):
                    nxt=here[0]+j,here[1]+l
                    if (not (j or l) or not 0<=nxt[0]<len(ys) or not 0<=nxt[1]<len(xs)
                            or not wet[nxt]):
                        continue
                    value=used+hypot(j,l)
                    if value<cost.get(nxt,float('inf')):
                        previous[nxt]=here
                        cost[nxt]=value
                        heappush(frontier,(value+remaining(nxt),value,nxt))
        route=[]
        while best is not None:
            route.append(pos(best))
            best=previous[best]
        self.cache=goal,route[::-1]
        return next((p for p in route if (p-start).norm()>.15 and self.clear(start,p,margin)),None)


def moving_contacts(world, own):
    contacts=[]
    for s in world.ships:
        if s.own or not s.alive or s.map_xy is None:
            continue
        xy=XY(s.map_xy[0]*world.map_width_km,(1-s.map_xy[1])*world.map_height_km)
        velocity=XY(0.,0.)
        if s.map_velocity_xy is not None:
            v=XY(s.map_velocity_xy[0]*world.map_width_km,-s.map_velocity_xy[1]*world.map_height_km)
            if v.norm()<=.22:
                velocity=v
        contacts.append((s.entity_id,xy,velocity,sum(hull_capsule(s.parameter_id)),s.team_id==own.team_id))
    return tuple(contacts)


def desired_bow(own,order,waypoint,speed,side_axis=None):
    start=centre(own)
    if waypoint is not None and (waypoint-order.aim).norm()>.03:
        return (waypoint-start).bearing()
    target=order.target
    if target is None or order.phase=='ram':
        return (order.aim-start).bearing() if (order.aim-start).norm()>.05 else own.heading_deg
    # Aim for a point on our side of the future target centre. Freeze the
    # passing axis once committed so following the bearing cannot pull us
    # into a circular chase after the crossing.
    axis=own.heading_deg if side_axis is None else side_axis
    rel=target.pos-start
    forward,right=unit(axis),unit(axis+90.)
    advance=max(.01,speed-target.velocity.dot(forward))
    time=min(24.,max(0.,rel.dot(forward)/advance))
    beam=max(.62,min(1.10,2.9*target.length+.23))
    cross=(target.at(time)-start).dot(right)-order.side*beam
    if time<1.3:
        return axis
    # The aim line opens gently for an incoming small hull and stays
    # nearly parallel for a broad target that is already on the right arc.
    leg=max(.7,speed*time)
    correction=degrees(atan2(cross,leg))
    return (axis+max(-60.,min(60.,correction)))%360


def steer(model, own, current, desired, order, water, collision_disks, torps, radius):
    """Score heading *after* centring and retain speed except on unsafe paths."""
    neutral=Controls(4,0)
    def predict(s,c,seconds):
        while seconds>1.e-9:
            dt=min(.25,seconds)
            s=model.advance(s,c,dt)
            seconds-=dt
        return s
    shift=abs(own.rudder_fraction)/model.parameters.rudder_rate_per_second
    coasting=predict(own,neutral,shift+1.25)
    delta=difference(desired,coasting.heading_deg)
    edge=max(.75,min(2.0,abs(own.speed_knots)*.027))
    intended=0 if abs(delta)<edge else (1 if delta>0 else -1)*(2 if abs(delta)>10 else 1)
    if current.rudder and intended*current.rudder<0 and abs(delta)<4:
        intended=0
    preferred=Controls(4,intended)
    margin=radius+.09
    allowed=order.target.id if order.phase=='ram' else None
    def score(c):
        s=own
        danger=0.
        track=[]
        for i in range(1,25):
            # The chosen detent can be replaced on the next decision.
            # Forecast neutralization if the target bow is already reached.
            if i<=2 or not c.rudder:
                cmd=c
            else:
                cmd=c if difference(desired,s.heading_deg)*c.rudder>5 else Controls(c.telegraph,0)
            s=model.advance(s,cmd,.5)
            t=i*.5
            track.append((s.x,s.north,s.heading_deg))
            for uid,pt,v,other,ally in collision_disks:
                if uid==allowed and not ally:
                    continue
                gap=hypot(s.x-pt.x-v.x*t,s.north-pt.north-v.north*t)-other-radius
                if gap<.14:
                    danger=max(danger,(.14-gap)*(1.1-t/24.))
            for torp in torps:
                if not torp.get('velocity_known'):
                    continue
                dx=s.x-torp['x']-t*torp['vx']
                dn=s.north-torp['north']-t*torp['vn']
                if dx*dx+dn*dn>.3**2:
                    continue
                side=unit(s.heading_deg+90.)
                across=abs(dx*side.x+dn*side.north)
                limit=.026+torp.get('uncertainty_km',.05)
                gap=max(across-limit,hypot(dx,dn)-radius-limit)
                if gap<0:
                    danger=max(danger,.2-gap)
        track=np.asarray(track)
        shore=float(np.min(water.distances(track[:,0],track[:,1])))
        danger=max(danger,margin-shore)
        turn=abs(difference(s.heading_deg,desired))
        penalty=turn+.55*abs(c.rudder-intended)+8*(4-c.telegraph)
        return (danger>0,danger,penalty),track
    rank,track=score(preferred)
    if not rank[0]:
        return preferred,track,'advance'
    choices=[(rank,preferred,track)]
    for gear in (4,3,2,0):
        for helm in (-2,2,-1,1,0):
            cmd=Controls(gear,helm)
            if cmd==preferred:
                continue
            risk,path=score(cmd)
            choices.append((risk,cmd,path))
        if any(not item[0][0] for item in choices):
            break
    _,cmd,track=min(choices,key=lambda x:x[0])
    return cmd,track,'avoid_observed_hazard'
