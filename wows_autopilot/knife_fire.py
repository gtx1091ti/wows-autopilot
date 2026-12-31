"""Two-sided torpedo interception. A water-plane solution has no input authority."""
from dataclasses import dataclass, replace
from math import asin, degrees, radians, ceil, sqrt

from .knife_damage import estimate, maneuver_room
from .knife_geometry import KNOT, centre, origin, unit, difference, contact_ray, nominal_ray, RELEASE_DELAY
from .knife_policy import live_pass, RELEASE_RANGE_KM

MAX_DISTANCE = RELEASE_RANGE_KM
PIVOT = .20
LAG = .08
AIM_ERROR = .35


def tube_pattern(kit,rack,lane):
    """Angular and transverse offsets in *flight* coordinates, in launch order.

    Three co-op recordings identify the leading rail of PFPT011 on
    both banks. It launches clockwise of the bore first on either side.
    Do not mirror its time sequence with the deck installation. Keep the
    prior convention for other weapons without two-bank evidence.
    """
    if rack.barrels!=3:
        # Nominal narrow fan. The order of the five physical rails is
        # not measured. timing() covers either end launching first.
        return ((rack.barrels-1)/2-lane)*rack.fan[0]/rack.barrels*rack.side,0.
    order=1 if kit.ammo==4282794832 else rack.side
    return (1-lane)*rack.fan[0]/3.*order,(.007,-.0005,-.008)[lane]*order


@dataclass(frozen=True)
class Solution:
    yaw: float | None
    reason: str
    keys: tuple = ()
    coverage: int = 0
    fire: bool = False
    fits: tuple = ()
    distance: float = 0.
    guarded: int = 0
    reference: float | None = None
    rate: float = 0.
    sufficient: float = 0.


def path_clear(water, pivot, angle, span, reach, speed, friends, delay, full_range):
    """Require clear water to contact and no ally crossing until end of run."""
    return _path_blocker(water,pivot,angle,span,reach,speed,friends,delay,full_range) is None


def _path_blocker(water,pivot,angle,span,reach,speed,friends,delay,full_range,*,narrow=None):
    bearing=unit(angle)
    widening=radians(span)
    if not water.clear(pivot,pivot+bearing*reach,.018,fan=widening):
        # A narrower pattern is diagnostic only. The selected fan
        # width is not confirmed by the HUD packet.
        if (narrow is not None and narrow<span and
                water.clear(pivot,pivot+bearing*reach,.018,fan=radians(narrow))):
            return 'wide_fan_terrain'
        return 'fan_terrain'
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
            return 'ally_in_fan'
    return None


def timing(kit, rack, i):
    # 60 kt: measured. Other projectiles: enclose both a fixed duration and
    # a fixed distance after the inter-tube delay, without marking them measured.
    if rack.barrels!=3:
        half=.5*(rack.barrels-1)*rack.interval
        first=PIVOT+(.64-PIVOT)*(60.*KNOT/kit.speed)
        return first+half,half+.08+abs(first-.64)
    delay=(.64,.78,1.075)[i]
    rail=PIVOT+i*rack.interval
    projected=rail+(delay-rail)*(60.*KNOT/kit.speed)
    return .5*(delay+projected),.04+abs(projected-delay)/2


def _lane_bands(kit, rack, pivot, target, yaw_bias, reference, centres=None):
    """Intervals for the camera axis which would put a lane on the waterline."""
    results=[]
    for lane in range(rack.barrels):
        at,error=timing(kit,rack,lane)
        ray=contact_ray(target,pivot,at,kit.speed)
        if not ray:
            continue
        angle,t=ray
        if not kit.arm+error<t<(kit.reach-.01)/kit.speed-error:
            continue
        spread,shift=tube_pattern(kit,rack,lane)
        start=pivot+unit(angle+90.)*shift
        points=[contact_ray(target,start,at,kit.speed,l,b)
                for l in (-target.length,target.length) for b in (-target.beam,target.beam)]
        if not all(points):
            continue
        angles=[difference(p[0],angle) for p in points]
        if min(p[1] for p in points)<=kit.arm+error or max(p[1] for p in points)*kit.speed>kit.reach:
            continue
        span=degrees(asin(min(.99,(.0065+target.velocity.norm()*error)/max(.05,t*kit.speed))))
        base=difference(angle-yaw_bias,reference)-spread
        if centres is not None:
            centres.append((base+min(angles)+AIM_ERROR,base+max(angles)-AIM_ERROR))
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


@dataclass(frozen=True)
class Window:
    centreline: float
    low: float
    high: float
    bands: tuple
    coverage: int
    rank: tuple

    def measured(self,angle):
        """Every currently eligible mount must retain a guarded intersection."""
        if not self.low<=angle<=self.high:
            return 0
        return self.intersections(angle)

    def intersections(self,angle):
        """How many lanes still fit even outside the maximum-count subinterval?"""
        return min(sum(a<=angle<=b for a,b in group) for group in self.bands)


def _window(kit,ready,pose,target,biases,bearing):
    """Compare complete patterns separately from their uncertainty margins.

    At high target speed, guaranteeing the outermost two lanes at one
    extreme may throw the third off the ship. First look for a common
    physical crossing, then for a robust aim inside it. Either mount
    may be picked for the first salvo and the second is re-aimed.
    """
    centres=[]
    bands=tuple(_lane_bands(kit,r,origin(pose,r.offset),target,bias,bearing,centres)
                for r,bias in zip(ready,biases))
    best=_best_overlap(bands)
    if not best:
        return None
    (common,total,_,_),aim,low,high=best
    count=ready[0].barrels
    if common==count:
        return Window(aim,low,high,bands,count,(count,count,count,total))
    independent=(common if len(bands)==1 else
                 min(_best_overlap([group])[0][0] for group in bands))
    if len(centres)==count*len(bands):
        left=max(a for a,_ in centres)
        right=min(b for _,b in centres)
        if left<right:
            mid=(left+right)/2
            guarded=[sum(a<=mid<=b for a,b in group) for group in bands]
            if min(guarded)>0:
                return Window(mid,left,right,bands,count,(count,independent,min(guarded),sum(guarded)))
    return Window(aim,low,high,bands,common,(common,independent,common,total))


def _parallax(ready,bearing,heading,depth):
    view=unit(bearing)*depth
    return [difference((view-r.offset.rotated(heading)).bearing(),bearing) for r in ready]


def _intercept_rate(kit,own,target,bearing,t):
    """World yaw rate of the moving intercept, independent of any camera correction."""
    movement=unit(own.heading_deg-own.course_slip_deg)*(own.speed_knots*KNOT)
    travel=target.velocity.rotated(target.turn*(RELEASE_DELAY+t))
    forward=unit(bearing)
    dt=(travel-movement).dot(forward)/max(.01,kit.speed-travel.dot(forward))
    return degrees((travel*(1.+dt)-movement).dot(unit(bearing+90.))/(t*kit.speed))


def _finishing_damage(kit,ready,pose,target,lanes):
    """The client can choose either ready rack. Require a finish from both.

    A first shot need not wait for redundant hits. In-flight credit still
    excludes a possible miss and only begins on a real reload receipt.
    """
    if (not lanes or not target.hp or not target.max_hp
            or not 0.<target.hp<=min(target.max_hp,ready[0].barrels*kit.nominal_damage)):
        return 0.
    floor=float('inf')
    for rack in ready:
        hit=estimate(kit,rack,pose,target,rack.yaw,0.)
        if not hit or hit.supported<target.hp:
            return 0.
        floor=min(floor,hit.supported)
    return floor


def _ready_pattern_covers_hp(kit, own, target, ready, forecast):
    """Do not spend a closing pass waiting for redundant nominal hits.

    Require a complete centreline pattern from *each* possible launcher and
    lethal conditional damage at the timing and aim bounds. This only
    compares now with waiting. It never books a kill or in-flight credit.
    """
    if (not forecast or not ready or not target.hp or not target.max_hp
            or not 0.<target.hp<=min(target.max_hp,ready[0].barrels*kit.nominal_damage)
            or target.velocity.dot(target.pos-centre(own))>=0.):
        return False
    path=forecast.course(PIVOT+LAG)
    for lag in (0.,-LAG,LAG):
        pose=path.at(PIVOT+lag)
        q=(target if not lag else replace(target,pos=target.at(lag),
           velocity=target.velocity.rotated(target.turn*lag),
           heading=(target.heading+target.turn*lag)%360.))
        for rack in ready:
            for error in (0.,-AIM_ERROR,AIM_ERROR):
                hit=estimate(kit,rack,pose,q,(rack.yaw+error)%360.,0.)
                if (not hit or hit.low<target.hp or
                        (not lag and not error and len(hit.sections)<rack.barrels)):
                    return False
    return True


def _support(target,bearing,arrival):
    """How much of a possible lateral manoeuvre the projected hull covers."""
    axis=unit(target.heading+target.turn*arrival)
    width=target.beam+target.length*abs(axis.dot(unit(bearing+90.)))
    room=maneuver_room(target,arrival)
    return width/(width+room) if width>0. else 0.


def better_window(kit, model, own, control, ready, target, bearing, biases, rank, forecast,
                  pursuit=False, encounter_heading=None, convergence=None, angular=False,
                  *, flight=None, water=None, friends=()):
    """Wait only for a reachable, higher-coverage release before passing.

    A second group needs its own observer / reload round trip. A future
    optimum that cannot leave time to train the remaining tubes is unusable.
    The model never certifies a future click; only current bore angles can.
    """
    if rank[2]>=ready[0].barrels:
        return False
    forward=unit(own.heading_deg)
    relative=unit(own.heading_deg-own.course_slip_deg)*(own.speed_knots*KNOT)-target.velocity
    separation=target.pos-centre(own)
    crossing=separation.dot(forward)/max(.01,relative.dot(forward))
    # In a stern chase the nearest point can precede the best aspect by
    # several seconds. Look through that point only when the enemy has
    # more room to evade than the projected hull width. This is a preview,
    # not permission for a shot beyond the live pass.
    chasing=False
    if pursuit and not angular and flight and target.velocity.dot(separation)>0.:
        arrival=flight+RELEASE_DELAY
        support=_support(target,bearing,arrival)
        chasing=support<.5
        current=rank[0]*support/arrival
    sweep=angular or chasing
    if sweep:
        # A kiting hull can be opening while the enemy remains in the
        # after arc. Bound the preview by when the target leaves range.
        rr=max(0.,MAX_DISTANCE**2-separation.dot(separation))
        vv=relative.dot(relative)
        rv=separation.dot(relative)
        crossing=(rv+sqrt(rv*rv+vv*rr))/vv if vv>1.e-8 else MAX_DISTANCE/kit.speed
    elif pursuit:
        crossing=min(crossing,separation.dot(relative)/max(.0001,relative.dot(relative)))
    # The measured 0.17–0.27 s first reload return, plus an observation.
    cadence=max(.32,max(m.interval for m in ready)+LAG)
    reserve=(len(ready)-1)*cadence
    # At the 2 km entrance the best small-hull aspect can still be five
    # seconds ahead. Preview through the pass, within one torpedo flight.
    until=min(MAX_DISTANCE/kit.speed,crossing-PIVOT-reserve)
    if until<=LAG:
        return False
    horizon=until+PIVOT+reserve
    path=forecast.course(horizon) if forecast is not None else None
    previous=own
    epoch=0.
    prior=difference(bearing,own.heading_deg+PIVOT*own.yaw_rate_deg_s)
    improvement=False
    finish=None
    for step in range(1,1+ceil((until+reserve)/cadence)):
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
        if (not sweep and not live_pass(pose,future,encounter_heading,pursuit)
                or sweep and (future.pos-centre(pose)).norm()>MAX_DISTANCE):
            break
        ray=contact_ray(future,centre(pose),RELEASE_DELAY,kit.speed)
        if ray is None or not kit.arm<ray[1]<kit.reach/kit.speed:
            break
        relative=difference(ray[0],pose.heading_deg)
        slew=abs(difference(relative,prior))/cadence
        if any(slew>=r.dps or not r.bears(relative,AIM_ERROR+LAG*slew) for r in ready):
            break
        prior=relative
        projected=(_parallax(ready,ray[0],pose.heading_deg,convergence)
                   if convergence else biases)
        if dt>until and not improvement:
            break
        # Compare a reachable firing corridor, on either an incoming
        # pass or a chase. A better angle behind a headland does not count.
        later=_window(kit,ready,pose,future,projected,ray[0])
        if not later or (not improvement and later.rank<=rank):
            improvement=False
            continue
        if chasing:
            due=ray[1]+RELEASE_DELAY
            gain=later.coverage*_support(future,ray[0],due)/(dt+due)
            if gain<=current:
                improvement=False
                continue
        centreline=ray[0]+later.centreline
        reach=min(kit.reach,ray[1]*kit.speed+target.length+.085)
        if water is None or not all(
                path_clear(water,origin(pose,r.offset),centreline+bias,max(r.fan)/2+AIM_ERROR,
                           reach,kit.speed,friends,dt+RELEASE_DELAY,kit.reach)
                for r,bias in zip(ready,projected)):
            improvement=False
            continue
        if not reserve or improvement and dt+1.e-9>=finish:
            return True
        if not improvement:
            improvement=True
            finish=dt+reserve
    return False


def close_pass_target(target):
    """Larger targets may retain a full pattern after crossing the normal 2 km line."""
    return (target.kind in ('Battleship','AirCarrier','Cruiser') and target.tracked
            and target.heading is not None and target.hp is not None and target.hp>0.)


def guarded_reach(kit,target,flight,hit):
    """Keep the entire wide cone up to contact, and the entire run for allies."""
    fallback=min(kit.reach,flight*kit.speed+target.length+.085)
    if hit and hit.protected_reach>0 and close_pass_target(target):
        return min(fallback,hit.protected_reach)
    return fallback


def preparation_times(own,target,bearing,ready,camera,lock):
    """Seconds to the release envelope and to train the real launchers."""
    rel=target.pos-centre(own)
    direct=rel.bearing()
    opening=abs(difference(direct,camera))
    closing=own.speed_knots*KNOT*unit(own.heading_deg-own.course_slip_deg).dot(unit(direct))-target.velocity.dot(unit(direct))
    until=max(0.,rel.norm()-MAX_DISTANCE)/max(.001,closing)
    lead=abs(difference(bearing,direct))
    train=max(max(abs(difference(bearing,r.yaw)),lead)/r.dps for r in ready)
    prepare=.52+.28+(.65 if not lock else 0.)+opening/150.+max(lead/150.,train)
    return until,prepare


def plan_release(kit, own, model, control, target, side, racks, camera, water, friends,
                 *, lock, selected, available=None, forecast=None, pursuit=False, encounter_heading=None,
                 convergence=None, angular=False,full_pattern=False):
    """Read every ready tube on this side, including both possible first racks."""
    rel=target.pos-centre(own)
    distance=rel.norm()
    if (side not in (-1,1) or distance<.01
            or not (angular and target.tracked and target.heading is not None
                    or live_pass(own,target,encounter_heading,pursuit))):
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
    nominal,failure=nominal_ray(target,centre(pose),kit,water)
    if failure:
        return hold(failure,None) if failure=='blocked_terrain' else hold(failure)
    bearing,t=nominal
    until,prepare=preparation_times(own,target,bearing,ready,camera,lock)
    # An earlier observation may train the camera. Only measured launcher
    # axes and a fresh full-pattern proof below can extend the release itself.
    extended=bool(full_pattern and angular and close_pass_target(target) and
                  distance<=min(5.,kit.reach))
    if not selected:
        # The gun view points at the hull, not the torpedo intercept.
        # Allow a full HUD observation, slot acknowledgement, lock transfer
        # when needed and both parallel slews before entering the fire zone.
        if not extended and distance>MAX_DISTANCE and until>prepare:
            return hold('approach',direct)
        return hold('select_torpedoes',direct)
    if not lock:
        return hold('acquire_lock',direct)
    rate=_intercept_rate(kit,own,target,bearing,t)
    inbound=distance>MAX_DISTANCE and not extended
    def train_only(reason,aim=bearing):
        return Solution(aim,'track_inbound' if inbound else reason,distance=distance,
                        reference=bearing,rate=rate)
    if inbound and until>3.:
        return train_only('track_inbound')
    relative=difference(bearing,pose.heading_deg)
    # Do not assume a particular rack will fire if more than one can bear.
    ready=[r for r in ready if r.bears(relative) or r.bears(difference(r.yaw,pose.heading_deg)) and r.aligned]
    if not ready:
        return train_only('await_side')
    biases=[difference(r.yaw,camera) for r in ready]
    transit=('align_tubes' if not all(r.aligned for r in ready) else
             'turrets_in_transit' if max(map(abs,biases))>5. else None)
    # Steer toward one geometric reference through range entry and rack
    # rotation. A delayed tube is feedback, never the next view target.
    tracking=(_parallax(ready,bearing,pose.heading_deg,convergence)
              if convergence else [0.]*len(ready) if transit else biases)
    window=_window(kit,ready,pose,target,tracking,bearing)
    measured=None
    if not (inbound or transit):
        measured=window if tracking is biases else _window(kit,ready,pose,target,biases,bearing)
        if not window:
            window=measured
    if not window:
        return train_only(transit or 'empty_intersection')
    centreline,low,high=window.centreline,window.low,window.high
    count=ready[0].barrels
    if window.rank[2]==count and len(ready)==1:
        # With just one mount left the entire interval is usable. Track
        # inside the trailing half when the sight line is rotating close
        # to the physical slew limit. This leaves the tube time to settle.
        relative_rate=rate-own.yaw_rate_deg_s
        amount=max(-1.,min(1.,relative_rate/ready[0].dps))
        # Allow for the next observation while staying away from the edge
        # of the band. Stopping on the limit causes lock/align oscillation.
        centreline-=amount*max(0.,(high-low)/2.-AIM_ERROR-.02*abs(relative_rate))
    aim=(bearing+centreline)%360.
    if inbound or transit:
        return train_only(transit,aim)
    # Independently validate the actual, current tube axes. A good
    # predicted window can move the view but cannot authorize the click.
    if not measured:
        return train_only('empty_intersection',aim)
    window=measured
    offset=difference(camera,bearing)
    guarded=window.measured(offset)
    def wait(reason):
        return Solution(aim,reason,coverage=window.coverage,distance=distance,
                        guarded=guarded,reference=bearing,rate=rate)
    finish=0.
    if not guarded or window.rank[2]<count:
        lanes=guarded or window.intersections(offset)
        finish=_finishing_damage(kit,ready,pose,target,lanes)
        if finish:
            guarded=lanes
    if not guarded:
        return wait('align_fan')
    if distance>MAX_DISTANCE and guarded!=count:
        return wait('full_pattern_required')
    for r in ready:
        if not r.bears(difference(r.yaw,pose.heading_deg),AIM_ERROR+abs(pose.yaw_rate_deg_s)*LAG):
            return wait('edge_of_arc')
        pivot=origin(pose,r.offset)
        hit=estimate(kit,r,pose,target,r.yaw,0.) if guarded==count and close_pass_target(target) else None
        if distance>MAX_DISTANCE and (not hit or not 0.<hit.protected_reach<=kit.reach):
            return wait('outside_supported_envelope')
        reach=guarded_reach(kit,target,t,hit)
        blocked=_path_blocker(water,pivot,r.yaw,max(r.fan)/2+AIM_ERROR,reach,kit.speed,
                              friends,RELEASE_DELAY,kit.reach,narrow=min(r.fan)/2+AIM_ERROR)
        if blocked:
            return wait(blocked)
    if not finish and better_window(kit,model,own,control,ready,target,bearing,biases,window.rank,forecast,
                     pursuit,encounter_heading,convergence,angular,flight=t,water=water,friends=friends):
        if not _ready_pattern_covers_hp(kit,own,target,ready,forecast):
            return wait('closing_for_more_lanes')
    return Solution(aim,'release',tuple(r.key for r in ready),guarded if finish else window.coverage,
                    True,(window.low,window.high),distance,guarded,bearing,rate,finish)
