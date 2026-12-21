"""Two-sided torpedo interception. A water-plane solution has no input authority."""
from dataclasses import dataclass, replace
from math import asin, degrees, radians

from .knife_geometry import KNOT, centre, origin, unit, difference
from .knife_policy import intercept, meeting

MAX_DISTANCE = 2.0
PIVOT = .20
LAG = .08
AIM_ERROR = .35


@dataclass(frozen=True)
class Solution:
    yaw: float | None
    reason: str
    keys: tuple = ()
    coverage: int = 0
    fire: bool = False
    fits: tuple = ()
    distance: float = 0.


def contact_ray(target, source, at, speed, along=0., across=0.):
    """Continue the observed motion and re-linearize a turn at arrival."""
    offset=unit(target.heading)*along + unit(target.heading+90.)*across
    delta=target.at(at)+offset.rotated(target.turn*at)-source
    t=intercept(delta, target.velocity.rotated(target.turn*at), speed)
    if t is None:
        return None
    if abs(target.turn)>.01:
        for _ in range(3):
            epoch=at+t
            delta=target.at(epoch)+offset.rotated(target.turn*epoch)-source
            v=target.velocity.rotated(target.turn*epoch)
            t=intercept(delta-v*t,v,speed)
            if t is None:
                return None
    p=target.at(at+t)+offset.rotated(target.turn*(at+t))-source
    return (p.bearing(),t) if p.norm()>.001 else None


def path_clear(water, pivot, angle, span, reach, speed, friends, delay, full_range):
    """Require clear water to contact and no ally crossing until end of run."""
    bearing=unit(angle)
    widening=radians(span)
    if not water.clear(pivot,pivot+bearing*reach,.018,fan=widening):
        return False
    for pos,velocity,radius in friends:
        rel=pos+velocity*delay-pivot
        v=velocity-bearing*speed
        # Minimum squared clearance to the expanding cone on this interval.
        r=radius+.035+velocity.norm()*.4
        end=full_range/speed
        k=widening*speed
        a=v.dot(v)-k*k
        b=rel.dot(v)-r*k
        t=max(0.,min(end,-b/a)) if a>0 else end
        if min(rel.dot(rel)-r*r,(rel+v*t).dot(rel+v*t)-(r+k*t)**2,
               (rel+v*end).dot(rel+v*end)-(r+k*end)**2)<=0:
            return False
    return True


def timing(kit, rack, i):
    # 60 kt: measured. Other projectiles: enclose both a fixed duration and
    # a fixed distance after the inter-tube delay, without marking them measured.
    delay=(.64,.78,1.075)[i]
    rail=PIVOT+i*rack.interval
    projected=rail+(delay-rail)*(60.*KNOT/kit.speed)
    return .5*(delay+projected),.04+abs(projected-delay)/2


def _lane_bands(kit, rack, pivot, target, yaw_bias, reference):
    """Intervals for the camera axis which would put a lane on the waterline."""
    results=[]
    nominal=rack.fan[0]/3.
    for lane in range(3):
        at,error=timing(kit,rack,lane)
        ray=contact_ray(target,pivot,at,kit.speed)
        if not ray:
            continue
        angle,t=ray
        if not kit.arm+error<t<(kit.reach-.01)/kit.speed-error:
            continue
        shift=(.007,-.0005,-.008)[lane]*rack.side
        start=pivot+unit(angle+90.)*shift
        points=[contact_ray(target,start,at,kit.speed,l,b)
                for l in (-target.length,target.length) for b in (-target.beam,target.beam)]
        if not all(points):
            continue
        angles=[difference(p[0],angle) for p in points]
        if min(p[1] for p in points)<=kit.arm+error or max(p[1] for p in points)*kit.speed>kit.reach:
            continue
        span=degrees(asin(min(.99,(.0065+target.velocity.norm()*error)/max(.05,t*kit.speed))))
        base=difference(angle-yaw_bias,reference)-(1-lane)*nominal*rack.side
        lo=base+min(angles)+AIM_ERROR+span
        hi=base+max(angles)-AIM_ERROR-span
        if hi>lo:
            results.append((lo,hi))
    return results


def _best_overlap(groups):
    """Prefer the maximum minimum lane count, then total count and angular margin."""
    edges=sorted(set(p for group in groups for interval in group for p in interval))
    best=None
    for a,b in zip(edges,edges[1:]):
        aim=(a+b)/2
        scores=[sum(lo<=aim<=hi for lo,hi in g) for g in groups]
        if not scores or not min(scores):
            continue
        rank=(min(scores),sum(scores),b-a,-abs(aim))
        if best is None or rank>best[0]:
            best=rank,aim,a,b
    return best


def better_window(kit, model, own, control, ready, target, bearing, biases, rank, forecast):
    """Wait only for a reachable, higher-coverage release before passing.

    A second group needs its own observer / reload round trip. A future
    optimum that cannot leave time to train the remaining tubes is unusable.
    The model never certifies a future click; only current bore angles can.
    """
    if rank[0]>=3:
        return False
    forward=unit(own.heading_deg)
    closing=max(.01,own.speed_knots*KNOT-target.velocity.dot(forward))
    crossing=(target.pos-centre(own)).dot(forward)/closing
    # The measured 0.17–0.27 s first reload return, plus an observation.
    cadence=max(.32,max(m.interval for m in ready)+LAG)
    reserve=(len(ready)-1)*cadence
    until=min(2.4,crossing-PIVOT-reserve)
    if until<=LAG:
        return False
    horizon=until+PIVOT+reserve
    path=forecast.course(horizon) if forecast is not None else None
    previous=own
    epoch=0.
    prior=difference(bearing,own.heading_deg+PIVOT*own.yaw_rate_deg_s)
    improvement=False
    finish=None
    for step in range(1,10):
        dt=step*cadence
        if dt>until+reserve:
            break
        if path is not None:
            pose=path.at(dt+PIVOT)
        else:
            pose=model.advance(previous,control,dt+PIVOT-epoch)
            previous,epoch=pose,dt+PIVOT
        future=replace(target,pos=target.at(dt),velocity=target.velocity.rotated(target.turn*dt),
                       heading=(target.heading+target.turn*dt)%360.)
        if not meeting(pose,future):
            break
        ray=contact_ray(future,centre(pose),.78,kit.speed)
        if ray is None or not kit.arm<ray[1]<kit.reach/kit.speed:
            break
        relative=difference(ray[0],pose.heading_deg)
        slew=abs(difference(relative,prior))/cadence
        if any(slew>=r.dps or not r.bears(relative,AIM_ERROR+LAG*slew) for r in ready):
            break
        prior=relative
        if improvement:
            if dt>=finish:
                return True
            continue
        if dt>until:
            break
        bands=[_lane_bands(kit,r,origin(pose,r.offset),future,bias,ray[0])
               for r,bias in zip(ready,biases)]
        candidate=_best_overlap(bands)
        if candidate and candidate[0][:2]>rank[:2]:
            if not reserve:
                return True
            improvement=True
            finish=dt+reserve
    return False


def plan_release(kit, own, model, control, target, side, racks, camera, water, friends,
                 *, lock, selected, available=None, forecast=None):
    """Read every ready tube on this side, including both possible first racks."""
    rel=target.pos-centre(own)
    distance=rel.norm()
    if side not in (-1,1) or distance<.01 or not meeting(own,target):
        return Solution(None,'contact_passed')
    direct=rel.bearing()
    def hold(reason, aim=direct):
        return Solution(aim,reason,distance=distance)
    ready=[r for r in racks if r.side==side and r.ready and (available is None or r.key in available)]
    if not ready:
        return hold('side_unavailable')
    if target.heading is None or not target.tracked:
        return hold('acquiring_course')
    pose=(forecast.course(PIVOT).at(PIVOT) if forecast is not None else model.advance(own,control,PIVOT))
    nominal=contact_ray(target,centre(pose),.78,kit.speed)
    if not nominal:
        return hold('no_intersection')
    bearing,t=nominal
    if not kit.arm<t<kit.reach/kit.speed:
        return hold('outside_armed_reach')
    if not water.clear(centre(pose),target.at(t+.78),.055):
        return hold('blocked_terrain',None)
    opening=abs(difference(direct,camera))
    closing=own.speed_knots*KNOT*unit(own.heading_deg-own.course_slip_deg).dot(unit(direct))-target.velocity.dot(unit(direct))
    until=(distance-MAX_DISTANCE)/max(.001,closing)
    if not selected:
        if distance>MAX_DISTANCE and until>max(1.,.4+opening/150.+max(
                abs(difference(bearing,r.yaw))/r.dps for r in ready)):
            return hold('approach',direct)
        return hold('select_torpedoes',direct)
    if not lock:
        return hold('acquire_lock',direct)
    if distance>MAX_DISTANCE:
        return hold('track_inbound',bearing)
    relative=difference(bearing,pose.heading_deg)
    # Do not assume a particular rack will fire if more than one can bear.
    ready=[r for r in ready if r.bears(relative) or r.bears(difference(r.yaw,pose.heading_deg)) and r.aligned]
    if not ready:
        return hold('await_side',bearing)
    if not all(r.aligned for r in ready):
        return hold('align_tubes',bearing)
    biases=[difference(r.yaw,camera) for r in ready]
    if max(map(abs,biases))>5.:
        return hold('turrets_in_transit',bearing)
    lanes=[_lane_bands(kit,r,origin(pose,r.offset),target,bias,bearing)
           for r,bias in zip(ready,biases)]
    best=_best_overlap(lanes)
    if not best:
        return hold('empty_intersection',bearing)
    rank,centreline,low,high=best
    aim=(bearing+centreline)%360.
    def wait(reason):
        return Solution(aim,reason,coverage=rank[0],distance=distance)
    if not low<=difference(camera,bearing)<=high:
        return wait('align_fan')
    if better_window(kit,model,own,control,ready,target,bearing,biases,rank,forecast):
        return wait('closing_for_more_lanes')
    for r in ready:
        if not r.bears(difference(r.yaw,pose.heading_deg),AIM_ERROR+abs(pose.yaw_rate_deg_s)*LAG):
            return wait('edge_of_arc')
        pivot=origin(pose,r.offset)
        reach=min(kit.reach,t*kit.speed+target.length+.085)
        if not path_clear(water,pivot,r.yaw,max(r.fan)/2+AIM_ERROR,reach,kit.speed,friends,.78,kit.reach):
            return wait('terrain_or_ally')
    return Solution(aim,'release',tuple(r.key for r in ready),rank[0],True,(low,high),distance)
