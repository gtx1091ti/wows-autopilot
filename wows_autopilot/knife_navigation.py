"""Open-water intercepts and shortest safe water corridors for knife destroyers."""
from functools import lru_cache
from math import atan2, ceil, degrees, hypot, sqrt

import numpy as np
from scipy.ndimage import map_coordinates
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

from .control_rollout import Controls, MotionState
from .fleet_motion import hull_capsule
from .knife_geometry import XY, centre, difference, unit
from .knife_policy import pass_offset, RELEASE_RANGE_KM
from .surface_course import collision_course

# The field is the very same verified shoreline the execution guard uses.
# All public coordinates in this module use SW origin and north-positive km.
class AdvanceLine:
    """Keep the birth lane fixed across helm changes and brief visibility gaps.

    Choose a point on that line ahead of our progress. Shoreline routing may
    go round an island but neither a current rudder nor the map's cap order
    gets a vote in the strategic direction.
    """
    def __init__(self, start, heading, width, height, turning_radius):
        self.start=start
        self.forward=unit(heading)
        self.extent=XY(width,height)
        self.inset=max(1.,2.*turning_radius)
        self.radius=turning_radius
        self.leg=max(4.*turning_radius,min(width,height)/4.)
        self.goal=start
        self.limit=self._distance(start,self.forward)
        self.progress=0.
        self.sweep=None

    def _distance(self, point, direction):
        return max(0.,min(((bound-self.inset if v>0 else self.inset)-p)/v
                         for p,v,bound in zip(point,direction,self.extent) if abs(v)>1.e-8))

    def encounter(self, here, target, speed, reach):
        """Is a pass reachable from our approach without abandoning this lane?"""
        line=self.sweep or self.forward
        cross=line.rotated(90.)
        offset=target.pos-here
        if offset.norm()<=reach:
            # Actual visibility, facing, weapon arcs and water are still checked.
            return True
        along=offset.dot(line)
        if along<=0.:
            return False
        dt=along/max(.01,speed-target.velocity.dot(line))
        # Use only the near part of the measured course. A remote dot pointing
        # straight south gives no reason to cross an entire chain of islands.
        aim=target.at(min(18.,dt))
        travel=min(self.leg,speed*dt)
        width=reach+min(.5*travel,2.*self.radius)
        if abs((aim-here).dot(cross))>width:
            return False
        # Drifting around the end of an island must not repeatedly move
        # the lane itself. Farther ahead, allow room to come back from a bend.
        if self.sweep is None and (here-self.start).dot(line)<self.leg:
            if abs((aim-self.start).dot(cross))>width+self.radius:
                return False
        return True

    def ahead(self, here, speed=0.):
        along=(here-self.start).dot(self.forward)
        # Do not wait until the hull is nearly at a point just in front of
        # an island before letting the water search see the next leg.
        entry=max(self.inset,min(self.leg*.65,max(0.,speed)*16.+self.radius))
        if self.sweep is not None:
            if (self.goal-here).dot(self.sweep)>self.inset:
                return self.goal
            self.sweep=self.sweep*(-1.)
        elif self.limit-along>self.inset:
            if self.progress-along<entry:
                self.progress=min(self.limit,max(self.progress,along)+self.leg)
                self.goal=self.start+self.forward*self.progress
            return self.goal
        else:
            # Reached the far edge without another head-on encounter.
            # Search along the edge towards the larger remaining water area.
            right=self.forward.rotated(90.)
            self.sweep=right if self._distance(here,right)>self._distance(here,right*(-1.)) else right*(-1.)
        self.goal=here+self.sweep*self._distance(here,self.sweep)
        return self.goal


class Water:
    STRIDE=.22

    def __init__(self, field):
        self.field=field
        self.width,self.height=field.width,field.height
        self.cache=None
        self.backing=None
        self.audit=None
        self._grid=None
        self._network=None
        self._costs=None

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
        if np.all(values>pad+(1+fan)*distance/(2*n)+ratio*distance*fan):
            return True
        if fan or distance<=.02 or np.min(values)<=pad:
            return False
        # Resolve a near-threshold segment more finely with the same
        # half-sample clearance proof used by the wet-edge graph.
        n=ceil(distance/.02)
        ratio=np.linspace(0.,1.,n+1)
        values=self.distances(start.x+delta.x*ratio,start.north+delta.north*ratio)
        return bool(np.all(values>pad+distance/(2*n)))

    def _field_grid(self):
        if self._grid is None:
            step=self.STRIDE
            X,Y=np.meshgrid(np.arange(step/2,self.width,step),np.arange(step/2,self.height,step))
            self._grid=X,Y,self.distances(X,Y)
        return self._grid

    def _routes(self, start, margin, turning_radius):
        """One connected water graph for both target timing and actual steering."""
        X,Y,depth=self._field_grid()
        step=self.STRIDE
        key=(margin,turning_radius)
        if self._network is None or self._network[0]!=key:
            wet=depth>margin
            ids=np.arange(wet.size,dtype=np.int32).reshape(wet.shape)
            src=[];dst=[]
            for dy,dx in ((0,1),(1,0),(1,1),(1,-1)):
                a=ids[:ids.shape[0]-dy,max(0,-dx):ids.shape[1]-max(0,dx)]
                b=ids[dy:,max(0,dx):ids.shape[1]-max(0,-dx)]
                mask=wet.flat[a]&wet.flat[b]
                left,right=a[mask],b[mask]
                # Keep the half-diagonal proof for deep water. Re-sample
                # shallow edges at actual points along the segment so a
                # navigable strait cannot vanish between coarse cells.
                length=step*hypot(dx,dy)
                narrow=np.minimum(depth.flat[left],depth.flat[right])<=margin+length*.5
                if narrow.any():
                    x=X.flat[left[narrow]]
                    n=Y.flat[left[narrow]]
                    count=ceil(length/.02)
                    valid=np.ones(len(x),dtype=bool)
                    for f in np.linspace(0.,1.,count+1):
                        valid&=self.distances(x+dx*f*step,n+dy*f*step)>margin+length/(2*count)
                    keep=~narrow
                    keep[narrow]=valid
                    left,right=left[keep],right[keep]
                src.extend((left,right))
                dst.extend((right,left))
            src,dst=np.concatenate(src),np.concatenate(dst)
            weight=np.hypot(X.flat[src]-X.flat[dst],Y.flat[src]-Y.flat[dst])
            weight*=1.+np.maximum(0.,margin+turning_radius-depth.flat[dst])**2
            graph=csr_matrix((weight,(src,dst)),shape=(wet.size,wet.size))
            self._network=key,wet,graph
            self._costs=None
        _,wet,graph=self._network

        def endpoint(point):
            col,row=int(point.x/step),int(point.north/step)
            if not (0<=row<X.shape[0] and 0<=col<X.shape[1]):
                return None
            if wet[row,col] and depth[row,col]>margin+.71*step:
                k=row*X.shape[1]+col
                return k,hypot(X.flat[k]-point.x,Y.flat[k]-point.north)
            local=np.s_[max(0,row-4):row+5,max(0,col-4):col+5]
            dist=np.where(wet[local],(X[local]-point.x)**2+(Y[local]-point.north)**2,np.inf)
            if not np.isfinite(dist.min()):
                return None
            i,j=np.unravel_index(int(np.argmin(dist)),dist.shape)
            k=(local[0].start+i)*X.shape[1]+local[1].start+j
            if self.clear(point,XY(X.flat[k],Y.flat[k]),margin):
                return k,float(dist[i,j]**.5)
            return None
        root=endpoint(start)
        if root is None:
            return None
        if self._costs is None or self._costs[0]!=root[0]:
            dist,previous=dijkstra(graph,indices=int(root[0]),return_predecessors=True)
            self._costs=(root[0],dist,previous)
        return root,self._costs[1],self._costs[2],endpoint

    def route_length(self,start,goal,radius,turning_radius,limit):
        """A dry contact position cannot authorize a fictitious intercept."""
        direct=(goal-start).norm()
        margin=radius+.12
        if direct>limit:
            return None
        if self.clear(start,goal,margin):
            return direct
        network=self._routes(start,margin,turning_radius)
        if network is None:
            return None
        root,dist,_,endpoint=network
        finish=endpoint(goal)
        if finish is None:
            return None
        total=float(dist[finish[0]])+root[1]+finish[1]
        return max(direct,total) if total<=limit else None

    def approach_waypoint(self,start,order,radius,turning_radius):
        # Confinement is already priced on every edge. Requiring an
        # additional half turning radius here used to send a clear
        # central passage around either end of the island chain.
        return self.waypoint(start,order.aim,radius,turning_radius)

    def transit(self,here,forward,goal,radius,turn_radius):
        """Keep the usable exit when neither side has room to turn back.

        The waypoint must still be on a clear segment of the connected
        route. The coast and ship guards retain their full authority.
        """
        if (goal-here).dot(forward)<=0.:
            return None
        beam=forward.rotated(90.)
        if any(self.clear(here,here+beam*(sign*2.*turn_radius),radius+.12)
               for sign in (-1,1)):
            return None
        point=self.waypoint(here,goal,radius,turn_radius)
        if not point or (point-here).dot(forward)<=.01:
            return None
        # Following the furthest visible vertex cuts the inside of a
        # bend. Compare the usable *length* of water on both sides of
        # the centreline, retaining room to pass an approaching hull.
        chord=point-here
        along=chord.dot(forward)
        reach=min(along,1.5*turn_radius)
        if reach<.18:
            return point
        delta=chord*(reach/along)
        offsets=np.linspace(-turn_radius,turn_radius,2*ceil(turn_radius/.025)+1)
        dx=delta.x+beam.x*offsets
        dn=delta.north+beam.north*offsets
        lengths=np.hypot(dx,dn)
        count=ceil(float(lengths.max())/.05)
        fraction=np.linspace(0.,1.,count+1)[None,:]
        depth=self.distances(here.x+fraction*dx[:,None],here.north+fraction*dn[:,None])
        safe=np.min(depth,axis=1)>radius+.12+lengths/(2*count)
        if not safe.any():
            return point
        score=np.mean(np.minimum(depth,radius+turn_radius),axis=1)-.05*abs(offsets)
        best=int(np.argmax(np.where(safe,score,-np.inf)))
        return here+XY(float(dx[best]),float(dn[best]))

    def waypoint(self,start,goal,radius,turning_radius=0.):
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
        network=self._routes(start,margin,turning_radius)
        if network is None:
            return None
        root,dist,previous,endpoint=network
        X,Y,_=self._grid
        finish=endpoint(goal)
        if finish is None or not np.isfinite(dist[finish[0]]):
            # A coarse strategic waypoint can land on a bank. Only a
            # reachable water cell can stand in for it, never the rock.
            error=(X-goal.x)**2+(Y-goal.north)**2
            index=int(np.argmin(np.where(np.isfinite(dist),error.ravel(),np.inf)))
        else:
            index=finish[0]
        route=[]
        while index>=0 and index!=root[0]:
            route.append(XY(float(X.flat[index]),float(Y.flat[index])))
            index=int(previous[index])
        if index!=root[0]:
            return None
        self.cache=goal,route[::-1]
        return next((p for p in route if (p-start).norm()>.15 and self.clear(start,p,margin)),None)


def moving_contacts(world, own):
    contacts=[]
    for s in world.ships:
        if s.own or not s.alive or s.map_xy is None:
            continue
        xy=XY(s.map_xy[0]*world.map_width_km,(1-s.map_xy[1])*world.map_height_km)
        velocity=XY(0.,0.)
        ally=s.team_id==own.team_id
        course=getattr(s,'allied_course_km_s',None)
        extra=0.
        if ally and course is not None and len(course)==2 and hypot(*course)<=.22:
            velocity=XY(*course)
        else:
            v,extra=collision_course(s,world.map_width_km,world.map_height_km)
            if v is not None and hypot(*v)<=.22:
                velocity=XY(*v)
        contacts.append((s.entity_id,xy,velocity,sum(hull_capsule(s.parameter_id))+extra,ally))
    return tuple(contacts)


def traffic_geometry(own_parameter,contacts):
    """Known oriented hulls share the execution guard's shape model."""
    return (hull_capsule(own_parameter),
            {q.id:(hull_capsule(q.parameter),q.heading,q.turn) for q in contacts
             if q.tracked and q.heading is not None})


def traffic_gap(geometry,uid,t,x,n,h,pt,v,disc_gap,margin=.14):
    # Keep the outer disc as the broad phase and as the unknown-heading
    # fallback. Refine every pair that might enter the current envelope.
    if disc_gap>=margin or not geometry or uid not in geometry[1]:
        return disc_gap
    from .navigation_validation import hull_gap
    other,bow,rate=geometry[1][uid]
    mark=pt+v*t
    static=hull_gap(x,n,h,mark.x,mark.north,bow,geometry[0],other)
    if abs(rate)<.02:
        return static
    projected=hull_gap(x,n,h,mark.x,mark.north,bow+rate*min(t,4.),geometry[0],other)
    return min(static,projected)


def desired_bow(own,order,waypoint,speed,side_axis=None):
    start=centre(own)
    if waypoint is not None and (waypoint-order.aim).norm()>.03:
        return (waypoint-start).bearing()
    if order.course is not None:
        return order.course
    target=order.target
    if target is None or order.phase=='ram' or order.reason=='opportunity_on_course':
        return (order.aim-start).bearing() if (order.aim-start).norm()>.05 else own.heading_deg
    # Aim for a point on our side of the future target centre. Freeze the
    # passing axis once committed so following the bearing cannot pull us
    # into a circular chase after the crossing.
    axis=own.heading_deg if side_axis is None else side_axis
    rel=target.pos-start
    forward,right=unit(axis),unit(axis+90.)
    advance=max(.01,speed-target.velocity.dot(forward))
    beam=order.offset or pass_offset(target)
    # The last bank can complete anywhere from range entry to abeam.
    # Aim a tightened pass at the middle of that interval. Waiting until
    # abeam undershoots the required offset when the turn starts early.
    along=rel.dot(forward)
    if order.tightened:
        along-=.5*sqrt(max(0.,RELEASE_RANGE_KM**2-beam**2))
    time=min(24.,max(0.,along/advance))
    cross=(target.at(time)-start).dot(right)-order.side*beam
    if time<1.3:
        # The planned offset has already been made. Reversing back onto
        # the bearing frozen at acquisition can commit a full helm just
        # before the next ship appears on the opposite side.
        return own.heading_deg
    # The aim line opens gently for an incoming small hull and stays
    # nearly parallel for a broad target that is already on the right arc.
    leg=max(.7,speed*time)
    correction=degrees(atan2(cross,leg))
    return (axis+max(-60.,min(60.,correction)))%360


def remaining_bank_course(own,order,heading,kit,racks,inventory,water):
    """Keep a closing intercept on the loaded bank, including torpedo lead.

    This is a heading proposal only. Shoreline, incoming torpedoes, traffic
    and the independent current weapon sight keep their own decisions.
    """
    from .knife_fire import AIM_ERROR
    from .knife_geometry import KNOT, RELEASE_DELAY, contact_ray, nominal_ray
    from .knife_policy import PASS_HORIZON
    q,side=order.target,order.side
    if (order.phase!='pass' or not q or not q.tracked or side not in (-1,1)
            or not inventory.spent or inventory.ram or inventory.pending
            or inventory.sides(racks)!={side} or own.speed_knots<=0.):
        return heading
    relative=q.pos-centre(own)
    speed=own.speed_knots*KNOT
    velocity=unit(own.heading_deg-own.course_slip_deg)*speed
    closing=velocity-q.velocity
    distance=relative.norm()
    if (relative.dot(unit(own.heading_deg))<=0. or closing.dot(relative)<=0. or
            distance-RELEASE_RANGE_KM>PASS_HORIZON*closing.dot(relative)/distance):
        return heading
    ray,_=nominal_ray(q,centre(own),kit,water)
    if not ray:
        return heading
    az=ray[0]
    active=[r for r in racks if r.side==side and r.ready and r.key in inventory.ready]
    # Keep the whole fan inside the forward edge of the common sector.
    # The cost of a broad detour remains in PassPolicy.
    lead=side*difference(az,heading)
    limit=max(r.sector[0]+max(r.fan)*.5 for r in active)+AIM_ERROR
    if lead>=limit or abs(lead)>90.:
        return heading
    # An oncoming ship can open the fan by itself before range entry.
    # Opening against its *current* ray would turn away too early.
    if distance>RELEASE_RANGE_KM:
        dot=relative.dot(closing)
        d2=relative.dot(relative)-RELEASE_RANGE_KM**2
        discriminant=dot**2-closing.dot(closing)*d2
        if discriminant>=0.:
            at=d2/(dot+sqrt(discriminant))
            crossing=contact_ray(q,centre(own)+velocity*at,at+RELEASE_DELAY,kit.speed)
            if (crossing and kit.arm<crossing[1]<kit.reach/kit.speed and
                    all(r.bears(difference(crossing[0],own.heading_deg),AIM_ERROR+max(r.fan)*.5)
                        for r in active)):
                return heading
    opened=(az-side*limit)%360.
    if ((unit(opened)*speed-q.velocity).dot(relative)<=0 or
            abs(difference(opened,own.heading_deg))>=90.):
        return heading
    return opened


@lru_cache(maxsize=12)
def _exit_turn(model):
    """Nominal full-speed passage from the release boundary, facing north.

    Include two measured click/reload transitions, one planning half-frame
    and a helm detent. The 16 s curve is shared across moving contacts.
    This is an opportunity estimate. No trigger or control may use it as
    evidence that a rack fired or that contact is actually safe.
    """
    p=model.parameters.propulsion
    pose=MotionState(0.,0.,0.,p.max_forward,0.,0.,p.power_forward,4)
    curve=[]
    for i in range(64):
        helm=0 if i<3 else 1 if i==3 else 2
        pose=model.advance(pose,Controls(4,helm),.25)
        curve.append(((i+1)*.25,pose.x,pose.north,pose.heading_deg))
    return tuple(curve)


def final_pass_offset(model,parameter,q,axis,side,standard,minimum):
    """Bring the last bank closer only if a normal exit turn misses.

    The target motion is expressed in the prospective approach frame.
    Preserve both real capsule radii and the traffic guard's lateral margin.
    """
    from .navigation_validation import hull_gap
    own_hull,other=hull_capsule(parameter),hull_capsule(q.parameter)
    along=max(0.,RELEASE_RANGE_KM**2-standard**2)**.5
    relative=q.velocity.rotated(-axis)
    best=float('inf')
    for t,x,n,h in _exit_turn(model):
        north=along+relative.north*t
        if north-n>sum(own_hull)+sum(other):
            continue
        gap=hull_gap(side*x,n,side*h,side*standard+relative.x*t,north,q.heading-axis,
                     own_hull,other)
        if gap<=0.:
            return standard
        best=min(best,gap)
    # Only the transverse displacement during acknowledgement consumes
    # lateral clearance. Avoid driving through the lane to make a pass.
    return min(standard,max(minimum+.35*abs(relative.x),standard-best))


def continuing_contact(model,own,current,parameter,q):
    """An existing intercept may finish on this helm or one adjacent notch.

    Model observed inertia for 0.25 s before any proposed change. This
    projection grants no input: terrain, traffic and torpedoes still have
    to approve that exact notch.
    """
    from .navigation_validation import hull_gap
    own_hull,target_hull=hull_capsule(parameter),hull_capsule(q.parameter)
    if current.telegraph<=0 or own.speed_knots<=0:
        return None
    initial=hull_gap(own.x,own.north,own.heading_deg,q.pos.x,q.pos.north,q.heading,
                     own_hull,target_hull)
    poses={k:own for k in (current.rudder,current.rudder-1,current.rudder+1) if abs(k)<=2}
    for n in range(33):
        t=n*.125
        p=q.at(t)
        for k,pose in list(poses.items()):
            if n:
                cmd=current if n<=2 else Controls(4,k)
                pose=poses[k]=model.advance(pose,cmd,.125)
            gap=hull_gap(pose.x,pose.north,pose.heading_deg,p.x,p.north,q.heading+q.turn*t,
                         own_hull,target_hull)
            if gap<=0:
                return t,k
            # At high yaw the bow may still sweep into the other hull
            # while the centre-to-centre distance is already increasing.
            if gap>initial+.005:
                del poses[k]
        if not poses:
            break
    return None


def _detent(old, desired):
    return old+(desired>old)-(desired<old)


def turn_timing(model,own,current):
    """Share the two actual full-helm entry curves across intercept candidates.

    Return seconds to the requested bearing and km advanced along the
    exit heading. The final helm guard still rolls out the actual controls.
    """
    from bisect import bisect_left
    tracks={}
    def estimate(sign,angle):
        if angle<.5:
            return 0.,0.
        if sign not in tracks:
            state=own
            gear,helm=current.telegraph,current.rudder
            angles=[0.]
            samples=[(0.,XY(0.,0.))]
            swept=0.
            for step in range(1,97):
                if step%2==0:
                    gear=_detent(gear,4)
                    helm=_detent(helm,sign*2)
                after=model.advance(state,Controls(gear,helm),.25)
                swept+=sign*difference(after.heading_deg,state.heading_deg)
                state=after
                if swept>angles[-1]:
                    angles.append(swept)
                    samples.append((step*.25,centre(state)-centre(own)))
                if swept>=180.:
                    break
            tracks[sign]=angles,samples
        angles,samples=tracks[sign]
        idx=bisect_left(angles,angle)
        if idx==len(angles):
            # Very slow entry or an unusually long turn. Only the elapsed
            # part is known. Continue from there at the observed arc rate.
            seconds,offset=samples[-1]
            if len(angles)<2:
                return 24.,0.
            rate=(angles[-1]-angles[-2])/(seconds-samples[-2][0])
            seconds+=(angle-angles[-1])/max(1.,rate)
        else:
            t,a=samples[idx-1]
            u,b=samples[idx]
            fraction=(angle-angles[idx-1])/(angles[idx]-angles[idx-1])
            seconds=t+fraction*(u-t)
            offset=a+(b-a)*fraction
        return seconds,offset.dot(unit(own.heading_deg+sign*angle))
    return estimate


def _turn_path(model, own, current, order, desired, steps=32, *, keep_helm=False):
    """Apply both axes from the observed state; include inertia and helm release."""
    state=own
    gear,helm=current.telegraph,current.rudder
    remaining=difference(desired,own.heading_deg)
    follow=not keep_helm and order.telegraph>0 and order.rudder*remaining>0
    track=[]
    for i in range(steps):
        goal=order.rudder
        if follow:
            release=abs(state.rudder_fraction)/model.parameters.rudder_rate_per_second
            lead=state.yaw_rate_deg_s*(.5*release+.6)
            after=difference(desired,state.heading_deg+lead)
            if after*order.rudder<=0 or abs(after)<1.:
                goal=0
        # A turn away from a blocked heading must actually be rolled out
        # on that side; centring it at the first second hides open exits.
        gear=_detent(gear,order.telegraph)
        helm=_detent(helm,goal)
        if i==0:
            state=model.advance(state,current,.25)
        state=model.advance(state,Controls(gear,helm),.25 if i==0 else .5)
        track.append((state.x,state.north,state.heading_deg))
    return state,np.asarray(track)


def helm_for_heading(model,own,current,desired):
    """Use the same lead and release calculation for proposals and live steering."""
    neutral=Controls(4,0)
    coast=own
    remaining=abs(own.rudder_fraction)/model.parameters.rudder_rate_per_second+1.25
    while remaining>1.e-9:
        dt=min(.5,remaining)
        coast=model.advance(coast,neutral,dt)
        remaining-=dt
    delta=difference(desired,coast.heading_deg)
    edge=max(.75,min(2.0,abs(own.speed_knots)*.027))
    intended=0 if abs(delta)<edge else (1 if delta>0 else -1)*(2 if abs(delta)>10 else 1)
    if current.rudder and intended*current.rudder<0 and abs(delta)<4:
        intended=0
    return intended,delta


def steer(model, own, current, desired, order, water, collision_disks, torps, radius,
          *, waypoint=None, maneuver=None, geometry=None, contact_model=None, bank_turn=None):
    """Check an executable water turn, including stopping and backing clear."""
    from .terrain_field import capsule_clearance
    from .navigation_validation import SHIP_GAP_KM
    intended,delta=helm_for_heading(model,own,current,desired)
    if (order.phase=='ram' and order.contact_helm is not None and waypoint==order.aim):
        intended=order.contact_helm
    preferred=Controls(4,intended)
    if maneuver is not None:
        preferred=maneuver.first
        intended=preferred.rudder
    turn_radius=model.parameters.turning_radius_km
    margin=radius+.09
    allowed=order.target.id if order.phase=='ram' and order.target else None
    origin=centre(own)
    start=np.array((own.x,own.north,own.heading_deg))
    center=np.array((water.width/2,water.height/2,0.))
    initial=float(capsule_clearance(water.field,[start-center])[0])
    reach=max(own.speed_knots,model.parameters.propulsion.max_forward)
    near_land=initial<=reach*model.parameters.km_per_second_per_knot*20.+margin
    bearing=unit(desired)
    goal=waypoint or order.aim
    distance=(goal-origin).norm()
    candidates={}
    contact_plan=None
    def trial(c,keep_helm=False):
        key=(c,keep_helm)
        if key in candidates:
            return candidates[key]
        if maneuver is not None and c==preferred:
            end=maneuver.positions[-1]
            path=np.asarray([(v.x,v.north,v.heading_deg) for v in maneuver.positions])
        else:
            end,path=_turn_path(model,own,current,c,desired,keep_helm=keep_helm)
        # Test the same full ship envelope, including sweep between poses,
        # as the production release guard. Also retain the centre margin.
        gaps=capsule_clearance(water.field,np.vstack((start,path))-center)
        low,tail=float(gaps.min()),float(gaps[-1])
        near=float(water.distances(path[:,0],path[:,1]).min())
        shore=max(0.,.09-low,margin-near)
        if c.telegraph<0 and low>=initial-.007 and tail>initial+.05:
            # Existing encroachment can be unwound. The live guard still
            # disallows new shore contact and rechecks every emitted notch.
            shore=0.
        other=0.
        for i,(x,n,h) in enumerate(path,1):
            t=i*.5
            # The execution guard follows the whole 16 s path. A short
            # recentering step needs an exit before a forecast crossing.
            # Retain the existing short-range spacing as a floor.
            separation=max(.14,SHIP_GAP_KM+.01*t)
            for uid,pt,v,size,ally in collision_disks:
                if uid==allowed and not ally:
                    continue
                gap=hypot(x-pt.x-v.x*t,n-pt.north-v.north*t)-size-radius
                if not ally:
                    gap=traffic_gap(geometry,uid,t,x,n,h,pt,v,gap,separation)
                if gap<separation:
                    other=max(other,(separation-gap)*(1.1-t/24.))
            for torp in torps:
                if not torp.get('velocity_known'):
                    continue
                dx=x-torp['x']-t*torp['vx']
                dn=n-torp['north']-t*torp['vn']
                side=unit(h+90.)
                across=abs(dx*side.x+dn*side.north)
                limit=.026+torp.get('uncertainty_km',.05)
                gap=max(across-limit,hypot(dx,dn)-radius-limit)
                if gap<0:
                    other=max(other,.2-gap)
        moved=centre(end)-origin
        progress=distance-(goal-centre(end)).norm() if distance>turn_radius else moved.dot(bearing)
        turn=abs(difference(end.heading_deg,desired))
        cost=turn+.55*abs(c.rudder-intended)+8*(4-c.telegraph)-18.*progress
        result=dict(command=c,path=path,shore=shore,other=other,depth=low,tail=tail,
                    cost=cost,progress=progress,end=end,safe=not (shore or other))
        candidates[key]=result
        return result
    def select(candidate,reason):
        c=candidate['command']
        water.audit=dict(startKm=round(initial,3),minimumKm=round(candidate['depth'],3),
                         endKm=round(candidate['tail'],3),progressKm=round(candidate['progress'],3),
                         goalReachable=waypoint is not None,checked=len(candidates),
                         backing=water.backing is not None,preferredShore=bool(first['shore']),
                         preferredTraffic=bool(first['other']))
        if contact_plan and c==preferred:
            water.audit['contactPlan']=contact_plan
        if setup and candidate is setup_path:
            water.audit['lastBank']=setup[1]
        return c,candidate['path'],reason

    def release_margin():
        # Check the eventual release of the next notch, including a
        # half-helm nudge from neutral. Do not enter a turn for a moving
        # waypoint unless there is also room to get out of the turn.
        if not near_land or not intended:
            return None
        if abs(intended)==1 and (current.rudder!=0 or maneuver is not None):
            return None
        if abs(intended)==2 and abs(current.rudder-intended)>1:
            return None
        release=Controls(preferred.telegraph,int(intended/2))
        s=own
        # Two planning frames plus the actuator's delayed-ACK branch.
        for _ in range(6):
            s=model.advance(s,preferred,.5)
        path=[(s.x,s.north,s.heading_deg)]
        for _ in range(32):
            s=model.advance(s,release,.5)
            path.append((s.x,s.north,s.heading_deg))
        return float(capsule_clearance(water.field,np.asarray(path)-center).min())

    if allowed is not None and contact_model and water.backing is None and maneuver is None:
        from .knife_contact import contact_command
        selection=contact_command(contact_model[0],model,own,current,contact_model[1],order.target,
                                  trial,preferred)
        if selection:
            preferred,contact_plan=selection
            intended=preferred.rudder
    first=trial(preferred,bool(contact_plan and contact_plan['carryTurn']))
    setup=setup_path=None
    if first['safe'] and water.backing is None and waypoint is not None:
        # An inward half-turn may be useful after firing, but must pass
        # ordinary spacing checks *including* the intended weapon target.
        if bank_turn and not allowed and maneuver is None and order.phase=='pass':
            setup=bank_turn(preferred)
            if setup:
                setup_path=trial(setup[0],True)
                if setup_path['safe']:
                    return select(setup_path,'advance')
        clearance=release_margin()
        if clearance is not None and clearance<.11:
            smaller=trial(Controls(preferred.telegraph,int(intended/2)))
            if smaller['safe']:
                selected=select(smaller,'preserve_helm_release')
                water.audit['releaseGapKm']=round(clearance,3)
                return selected
        return select(first,'advance')
    # A return from reverse must offer a real powered turn; merely being
    # stationary or drifting backwards through a gap is not a viable exit.
    forward=[]
    for gear in (4,3,2,1):
        for helm in dict.fromkeys((intended,0,-2,2,-1,1)):
            c=Controls(gear,helm)
            path=trial(c)
            if (path['safe'] and path['end'].speed_knots>0 and
                    (water.backing is None or gear>=2 and
                     (path['progress']>.5*turn_radius or
                      abs(difference(path['end'].heading_deg,desired))<45.))):
                forward.append(path)
        # A clear full-speed detour can point across the lane and spoil
        # the next pass. Keep comparing lower gears while the best score
        # still costs a substantial turn after allowing for forward progress.
        if forward and (not near_land or water.backing is not None or
                        min(v['cost'] for v in forward)<35.):
            break
    if forward:
        choice=min(forward,key=lambda v:v['cost'])
        was_backing=water.backing is not None
        water.backing=None
        return select(choice,'clear_of_shore' if was_backing else 'avoid_observed_hazard')

    for helm in (0,intended,-2,2):
        trial(Controls(0,helm))
    stuck=bool(first['shore'] or water.backing is not None or waypoint is None and
               initial<turn_radius)
    if stuck:
        # Do not cancel an astern exit as soon as the first reverse ACK
        # arrives. Compare stern clearance and the heading available after
        # backing. A new ally or incoming torpedo can veto it on every tick.
        reverse=[trial(Controls(-1,h)) for h in (0,-2,2,-1,1)]
        def escape_score(v):
            helm=v['command'].rudder
            turn=abs(difference(desired,v['end'].heading_deg))
            gain=min(turn_radius,v['tail'])-initial
            continuity=0. if water.backing is None else 5.*abs(helm-water.backing)
            return turn-85.*gain+continuity
        exits=[v for v in reverse if v['safe'] and v['end'].speed_knots<0 and
               (v['tail']>=initial+.03 or v['tail']>turn_radius or
                abs(difference(desired,v['end'].heading_deg))+10.<abs(delta))]
        if exits:
            chosen=min(exits,key=escape_score)
            water.backing=chosen['command'].rudder
            return select(chosen,'back_clear_of_shore')
    # If motion has already carried us too close, compare the least harmful
    # braking curves. An unrelated moving hazard alone never orders reverse.
    def relief(v):
        return (max(v['shore'],v['other']),v['other'],v['shore'],v['cost'])
    chosen=min(candidates.values(),key=relief)
    if chosen['command'].telegraph<0:
        water.backing=chosen['command'].rudder
    return select(chosen,'brake_for_shore' if stuck else 'avoid_observed_hazard')
