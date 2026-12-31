"""Time-ranked passes and contact manoeuvres for knife destroyers.

Visibility and actuator authorization are checked separately by the runtime.
All distances are map km; all velocities are map km per simulation second.
"""
from dataclasses import dataclass, replace
from math import asin, atan2, cos, degrees, hypot, pi, radians, sin, sqrt, tan
from threading import RLock

from .knife_geometry import KNOT, Contact, XY, unit, centre, difference, intercept, nominal_ray

PORT, STARBOARD = -1, 1
SIDES = (PORT, STARBOARD)
READY, WORK, RELOAD, REPAIRING, DESTROYED = 1, 2, 3, 7, 8
LARGE = frozenset(('Battleship','AirCarrier'))
# The initial approach is one possible route. It does not delimit the
# firing arcs of the mounted launchers.
MAX_APPROACH_COS = -.5
RELEASE_RANGE_KM = 2.
PASS_HORIZON = 16.  # same horizon as the committed local helm projection


@dataclass(frozen=True)
class Target:
    id: int
    parameter: int
    kind: str
    pos: XY
    velocity: XY
    heading: float | None
    length: float
    beam: float
    turn: float = 0.
    tracked: bool = False
    hp: float | None = None
    max_hp: float | None = None

    def at(self, t):
        if abs(self.turn) < .001:
            return self.pos + self.velocity*t
        return Contact(self.id,self.pos,self.velocity,self.turn).at(t)


@dataclass(frozen=True)
class Rack:
    key: str
    side: int
    state: int
    hp: float
    status: int
    yaw: float
    aligned: bool
    offset: XY
    sector: tuple
    dps: float
    fan: tuple
    interval: float
    barrels: int = 3

    @property
    def ready(self):
        return self.state == READY and self.hp > 0 and self.status == 0

    def bears(self, angle, pad=0.):
        a = self.side*difference(angle,0.) if self.side else abs(difference(angle,0.))
        return self.sector[0]+pad < a < self.sector[1]-pad


def aiming_bank(racks,side):
    """Centreline mounts train on either side but keep one physical key."""
    if side not in SIDES:return ()
    return tuple(replace(r,side=side) if r.side==0 else r for r in racks)


@dataclass(frozen=True)
class Inventory:
    ready: frozenset
    spent: frozenset
    disabled: frozenset
    pending: tuple
    ram: bool
    generation: int
    discharged_once: bool = False
    flights: tuple = ()

    def sides(self, racks):
        return {s for r in racks if r.ready and r.key in self.ready
                for s in (SIDES if not r.side else (r.side,))}

    def covered(self, target, now):
        """Only an acknowledged salvo on this still-visible track can buy time."""
        if not target.hp or not target.tracked:
            return False
        return sum(q.credit(target,now) for q in self.flights)>=target.hp


class Salvos:
    """One ledger per battle. Initial loading or a disappearing marker is not a shot."""
    def __init__(self, layout, *, ram_after_spent=True):
        self.layout = dict(layout)
        self.ram_after_spent=ram_after_spent
        centreline=not ram_after_spent and len(self.layout)==2 and set(self.layout.values())=={0}
        if not centreline and (len(self.layout)!=4 or any(list(self.layout.values()).count(s)!=2 for s in SIDES)):
            raise ValueError('unidentified launcher layout')
        self.lock = RLock()
        self.last = -1.
        self.pending = None
        self.spent = set()
        self.ready = set()
        self.broken = set()
        self.generation = 0
        self.ram = False
        self.discharged_once = False
        self.flights = []
        self.estimates = {}
        self.events = []

    def snapshot(self):
        with self.lock:
            return Inventory(frozenset(self.ready), frozenset(self.spent), frozenset(self.broken),
                             self.pending[1] if self.pending else (), self.ram, self.generation,
                             self.discharged_once,tuple(self.flights))

    def drain(self):
        with self.lock:
            events,self.events=self.events,[]
            return events

    def reconcile(self,when,contacts):
        """A lost contact or a measured miss cannot regain old damage credit."""
        with self.lock:
            if not self.flights:
                return
            seen={q.id:q for q in contacts}
            active=[]
            for flight in self.flights:
                q=seen.get(flight.target)
                if q is None or q.hp==0 or q.parameter!=flight.parameter or when>=flight.until:
                    continue
                if q.tracked and flight.reserve>0 and not flight.credit(q,when):
                    self.events.append(dict(kind="knife_flight_diverged",at=when,target=q.id))
                    continue
                active.append(flight)
            self.flights=active

    def interrupt(self):
        """A manual or interrupted click cannot inherit a later reload receipt."""
        with self.lock:
            self.estimates.clear()
            self.flights.clear()
            if self.pending is not None:
                start, keys, unused = self.pending
                self.events.append(dict(kind='knife_ack_unresolved',at=start,racks=keys,
                                        reason='owner_changed'))
                self.pending=None

    def submitted(self, when, candidates, target, *, estimates=None):
        """Record only after a complete, scoped click. Never guess rack order."""
        with self.lock:
            keys=tuple(sorted(set(candidates)))
            if (self.pending or not keys or not set(keys)<=self.ready or
                    len({self.layout[k] for k in keys})!=1 or when<self.last):
                raise ValueError('salvo is not available')
            self.pending=(when,keys,target)
            self.estimates=dict(estimates or {})
            self.events.append(dict(kind='knife_release_pending',at=when,target=target,racks=keys))

    def observe(self, when, racks):
        with self.lock:
            if when <= self.last or len(racks)!=len(self.layout) or {r.key:r.side for r in racks}!=self.layout:
                return self.snapshot()
            self.last=when
            self.flights=[f for f in self.flights if f.until>when]
            current={r.key:r for r in racks}
            self.ready={r.key for r in racks if r.ready}
            self.broken={r.key for r in racks if r.state==DESTROYED}
            if self.ram and self.ready:
                self.generation+=1
                self.ram=False
                self.events.append(dict(kind='knife_rearmed',at=when,generation=self.generation))
            self.spent.difference_update(self.ready)
            if self.pending is not None:
                start, keys, target=self.pending
                confirmed=[k for k in keys if current[k].state==RELOAD and current[k].hp>0]
                if when > start and len(confirmed)==1 and when-start<=1.5:
                    key=confirmed[0]
                    self.spent.add(key)
                    self.ready.discard(key)
                    self.pending=None
                    flight=self.estimates.get(key)
                    if flight is not None and flight.target==target and flight.until>when:
                        self.flights.append(flight)
                    self.estimates.clear()
                    self.events.append(dict(kind='knife_reload_confirmed',at=when,launcher=key,
                                            target=target,side=self.layout[key],delay=when-start,
                                            estimate=flight.summary() if flight else None))
                elif len(confirmed)>1 or when-start>1.5:
                    self.estimates.clear()
                    self.events.append(dict(kind='knife_ack_unresolved',at=when,racks=keys,
                                            reason='ambiguous' if len(confirmed)>1 else 'timeout'))
                    self.pending=None
            # A repair overlay (state 7, status 2) can replace the reload
            # indicator after all four launches have been acknowledged.
            # It cannot confirm a launch or start/restart an intercept.
            # An actual ready tube already invalidated the ledger above.
            complete=(self.ram_after_spent and self.pending is None and self.spent==self.layout.keys() and
                      all(r.hp>0 and (r.state==RELOAD or
                          (self.ram and r.state==REPAIRING and r.status==2)) for r in racks))
            if not complete and self.ram:
                self.generation+=1
                self.ram=False
            if complete and not self.ram:
                self.ram=True
                self.discharged_once=True
                self.events.append(dict(kind='knife_all_spent',at=when,confirmed=sorted(self.spent)))
            return self.snapshot()


def pass_offset(target):
    return max(.62,min(1.10,2.9*target.length+.23))


def entry_range(offset,side,axis,target,racks,kit):
    """Forward span at which every usable tube can aim into the crossing.

    Resolve a moving target on the forward edge of the common sector.
    The instantaneous launch solution still verifies all three lanes, the
    tube's actual pose and the arming/run limits on the high-rate sample.
    """
    span=sqrt(max(0.,RELEASE_RANGE_KM**2-offset**2))
    arc=max((r.sector[0] for r in racks),default=0.)
    if not arc:
        return span
    limit=radians(arc+1.)
    if kit is None:
        return min(span,offset/tan(limit))
    lateral=target.velocity.dot(unit(axis+90.))*side
    relative=kit.speed*sin(limit)-lateral
    if relative<=0.:
        return span
    flight=offset/relative
    along=(kit.speed*cos(limit)-target.velocity.dot(unit(axis)))*flight
    return max(0.,min(span,along))


def meeting(own, target, encounter_heading=None):
    """Require a forward contact making progress towards our approach line."""
    rel=target.pos-centre(own)
    ahead=rel.dot(unit(own.heading_deg))
    distance=rel.norm()
    if ahead<=0 or distance<=.001 or target.heading is None:
        return False
    approach=target.velocity
    speed=approach.norm()
    if not target.tracked or speed<.003:
        return False
    reference=own.heading_deg if encounter_heading is None else encounter_heading
    return (approach.dot(rel)<0 and unit(target.heading).dot(rel)<0 and
            approach.dot(unit(reference))<=MAX_APPROACH_COS*speed)


def overtaken_on_course(own,target,advance=None):
    """Can the observed course itself bring this ship alongside in one rollout?

    No speed boost, turn or predicted visibility is assumed. This is a
    fallback after the first full discharge, never an opening pursuit.
    """
    if (not target.tracked or target.heading is None or own.speed_knots<=0. or
            (target.kind not in LARGE and target.kind!='Cruiser')):
        return False
    rel=target.pos-centre(own)
    axis=unit(own.heading_deg-own.course_slip_deg)
    ahead=rel.dot(axis)
    if ahead<=0. or rel.dot(unit(own.heading_deg))<=0.:
        return False
    speed=own.speed_knots*KNOT
    if advance is not None and (rel.dot(advance)<=0. or
                                speed*axis.dot(advance)<=target.velocity.dot(advance)):
        return False
    gain=speed-target.velocity.dot(axis)
    if gain<=0.:
        return False
    seconds=ahead/gain
    if seconds>16.:
        return False
    passing=target.at(seconds)-centre(own)-axis*(seconds*speed)
    return passing.norm()<=pass_offset(target)


def live_pass(own,target,encounter_heading=None,pursuit=False):
    """The latest sight can veto a pass planned on an earlier whole frame."""
    if not pursuit:
        return meeting(own,target,encounter_heading)
    delta=target.pos-centre(own)
    relative=target.velocity-unit(own.heading_deg-own.course_slip_deg)*(own.speed_knots*KNOT)
    return (target.tracked and target.heading is not None and
            delta.dot(unit(own.heading_deg))>0. and relative.dot(delta)<0.)


@dataclass(frozen=True)
class Order:
    phase: str
    target: Target | None
    side: int | None
    aim: XY
    reason: str
    offset: float | None = None
    contact_helm: int | None = None
    course: float | None = None
    tightened: bool = False
    # A verified subsequent leg, never an additional weapon lease.
    following: object | None = None
    # The axis on which this target and bank were evaluated. A coast
    # waypoint can supersede the course, but cannot redefine the crossing.
    encounter_axis: float | None = None


@dataclass(frozen=True)
class _Candidate:
    target: Target
    side: int | None
    aim: XY
    axis: float
    offset: float
    eta: float
    detour: float
    cost: float
    course: float | None = None
    # A course to reacquire a weapon window never authorizes a shot by itself.
    pursuit: bool = False
    routing_only: bool = False
    tightened: bool = False

    def rank(self):
        return self.cost,self.target.kind not in LARGE,self.target.id,-(self.side or 0)


class PassPolicy:
    """Choose the next actual pass or hull intercept in seconds of sailing.

    Only this layer ranks contacts. The sight, launcher ledger and release
    guard still own target confirmation, actual hits and permission to fire.
    """
    def __init__(self):
        self.water=self.kit=None
        self.radius=self.turn_radius=0.
        self.reset()

    def configure_water(self,water,radius,turn_radius,kit):
        self.water,self.radius,self.turn_radius,self.kit=water,radius,turn_radius,kit

    def reset(self):
        self.focus=self.side=self.phase=self.encounter_heading=self.last_seen=None
        self.transfer_pair=None
        self.engaged=False
        self.last_contact=None
        self.audit={}

    def retire(self,uid):
        """A confirmed sinking is not a temporary visibility gap."""
        if self.last_contact and self.last_contact[0]==uid:
            self.last_contact=None
        if self.focus==uid:
            self.focus=self.side=self.encounter_heading=None
        if self.last_seen and self.last_seen[0]==uid:
            self.last_seen=None

    def _first_bank(self,choices,first,speed,radius):
        """Prefer the exit with a direct path to the opposite bank.

        Keep the first encounter. Before training the tubes, compare the
        extra sailing time of its two possible passing lines. A blocked
        link earns no credit and cannot authorize the next launch.
        """
        if first.eta<=radius/speed or self.focus==first.target.id or first.pursuit:
            return first
        options=[c for c in choices if c.target.id==first.target.id and not c.pursuit and not c.routing_only]
        if len(options)<2:
            return first
        ahead=unit(first.axis)
        def chain(c):
            best=radius/speed
            for other in choices:
                if (other.routing_only or other.pursuit or other.target.id==c.target.id or other.side==c.side or
                        other.eta<=c.eta or other.detour>.03):
                    continue
                leg=other.aim-c.aim
                advance=leg.dot(ahead)
                if advance<=0.:
                    continue
                extra=(leg.norm()-advance)/speed
                if extra>=best:
                    continue
                if self.water and not self.water.clear(c.aim,other.aim,self.radius+.12):
                    continue
                best=extra
            return c.cost+best,c.rank()
        return min(options,key=chain)

    def _return_costs(self,choices,own,speed,radius):
        """Price the forward attack lost by turning back for a low-value hull.

        One salvo's card damage caps the value of a fresh pass. Never
        book it as damage dealt. A shot on the current course costs no
        change of route. Without another reachable ship there is no loss.
        """
        if not self.kit or len({c.target.id for c in choices})<2:
            return choices
        here=centre(own)
        def leg_cost(c):
            benefit=min(c.target.hp,3*self.kit.nominal_damage) if c.target.hp else None
            leg=c.aim-here
            length=leg.norm()
            course=c.course
            if course is None:
                course=leg.bearing() if length>.01 else own.heading_deg
            angle=radians(abs(difference(course,own.heading_deg)))
            return c,benefit,angle,leg,length
        # A rival needs a usable water approach, not an already known
        # final launcher bearing. Only price its best route once.
        legs=[leg_cost(c) for c in choices]
        rivals={}
        for item in sorted(legs,key=lambda x:x[0].rank()):
            rivals.setdefault(item[0].target.id,item)
        priced=[]
        for c,gain,angle,leg,length in legs:
            loss=0.
            for other,alternative,other_angle,route,span in rivals.values():
                if not gain or not alternative or gain>=alternative or other.target.id==c.target.id:
                    continue
                divert=max(0.,angle-other_angle)
                # Lost forward progress on the return leg. A distant ship
                # that we could still reach after turning need not wait.
                missed=radius*(divert-sin(divert))/speed
                missed+=min(c.eta,radius/speed)*(1.-cos(divert))
                if self.phase!='ram' and min(length,span)>.01:
                    # Initial steering can point the same way at two
                    # entirely different destinations. Charge only the
                    # part of the journey not shared with the better pass.
                    shared=max(0.,min(1.,leg.dot(route)/(length*span)))
                    missed=max(missed,min(c.eta,other.eta)*(1.-shared))
                loss=max(loss,missed*(1.-gain/alternative))
            priced.append(replace(c,cost=c.cost+loss) if loss else c)
        return priced

    def _rank(self,own,speed,q,side,available,axis,budget,turn_radius,offset,turn_timing,
              *, station=0.):
        here=centre(own)
        rel=q.pos-here
        if station:
            rel+=unit(q.heading)*station
        distance=rel.norm()
        if distance<.001:
            return None
        forward=unit(axis)
        right=unit(axis+90.)
        # At a turn the observed velocity is useful for a few seconds.
        # Continuing the measured yaw for a minute can send us around a loop.
        def projected(dt):
            short=min(4.,dt)
            p=q.at(short)+q.velocity.rotated(q.turn*short)*(dt-short)
            return p+unit(q.heading+q.turn*short)*station if station else p
        cross=rel.dot(right)
        shift=XY(0.,0.)
        # For a ram it is the bow which must reach a station on the
        # target. Requiring both map markers to coincide can put the
        # routing endpoint on land even on a clear, head-on intercept.
        reach=self.radius if side is None else 0.
        if side:
            shift=right*(side*offset)
            reach=entry_range(offset,side,axis,q,available,self.kit)
            if distance<2.8 and side*cross<-.10:
                return None
        near=side and distance<=RELEASE_RANGE_KM and side*cross>0.
        eta=0. if near else intercept(rel-shift,q.velocity,speed,reach)
        if eta is None:
            return None
        if not near:
            # Refine once for a moving, turning target.
            future=projected(eta)
            eta=intercept(future-here-shift-q.velocity*eta,q.velocity,speed,reach)
            if eta is None:
                return None
        expected=projected(eta)
        path=expected-here-shift
        course=path.bearing() if path.norm()>.01 else axis
        gate=expected-shift-unit(course)*min(reach,path.norm())
        # A tube can already bear while the desired passing line is
        # slightly astern. Never steer back towards it at that point.
        if near:
            gate=here
            course=own.heading_deg
        direct=(gate-here).norm()
        if direct>budget:
            return None
        deflection=abs(difference(course,own.heading_deg))
        if not near and deflection>=90.:
            return None
        length=direct
        if self.water and direct>.05:
            length=self.water.route_length(here,gate,self.radius,turn_radius,budget)
            if length is None:
                return None
        detour=length-direct
        # Turning and getting up to speed happen concurrently with sailing.
        # Charge lost forward progress, not a full stop before a turn.
        angle=radians(deflection)
        turn=turn_radius*angle/speed
        moving=max(0.,own.speed_knots*KNOT)
        start_loss=(1.-min(1.,moving/speed))*min(eta,turn_radius/speed)
        extra=turn_radius*(angle-sin(angle))/speed
        if turn_timing and deflection>=.5:
            turn,progress=turn_timing(1 if difference(course,own.heading_deg)>0. else -1,deflection)
            extra=max(0.,turn-progress/speed)
            start_loss=max(0.,start_loss-extra)
        eta=max(turn,eta+detour/speed+extra+start_loss)
        if eta*speed>budget:
            return None
        # An indirect route is useful only if the intercept is still ahead
        # when we emerge. Do not follow a stale meeting point around an island.
        end=projected(eta)
        if (end-here).dot(unit(own.heading_deg))<=0.:
            return None
        if detour>.03:
            arrival=end-shift-unit(course)*reach
            if (arrival-here).dot(unit(own.heading_deg))<=0.:
                return None
            dist=self.water.route_length(here,arrival,self.radius,turn_radius,budget)
            if dist is None:
                return None
            eta=max(eta,dist/speed)
            gate=arrival
        aim=end
        if side is None and reach:
            bearing=end-here
            if bearing.norm()>.01:
                aim=end-unit(bearing.bearing())*min(reach,bearing.norm())
                if self.water:
                    if not self.water.clear(aim,end,q.beam):
                        return None
                    if (aim-gate).norm()>.01 and self.water.route_length(
                            here,aim,self.radius,turn_radius,budget) is None:
                        return None
        yaw=rel.bearing()
        if side and self.water and self.kit:
            # The marker can be clear while the lead point is behind a
            # headland. Only extrapolate measured yaw over the near track.
            age=min(eta,4.)
            future=replace(q,pos=projected(eta),heading=(q.heading+q.turn*age)%360.,
                           velocity=q.velocity.rotated(q.turn*age),turn=q.turn if eta<4. else 0.)
            ray,failure=nominal_ray(future,gate,self.kit,self.water)
            if failure:
                return None
            yaw=ray[0]
        if side:
            # Continue past the release gate along the chosen side. In open
            # water the helm refines this with the measured relative course.
            until=max(0.,rel.dot(forward))/max(.01,speed-q.velocity.dot(forward))
            aim=projected(min(until,eta+RELEASE_RANGE_KM/speed))-shift
            if detour>.03:
                aim=gate
            elif (aim-here).dot(unit(own.heading_deg))<=0.:
                aim=here+unit(own.heading_deg)*turn_radius
        # The cost is expressed in seconds. Prefer closing bearings at
        # comparable ETA, not a class bonus large enough to cross the map.
        v=q.velocity.norm()
        inbound=max(0.,-q.velocity.dot(rel)/distance)
        crossing=(1.-min(1.,inbound/max(.003,v)))*turn_radius/speed
        score=eta+crossing
        if side and available:
            score=max(score,max(abs(difference(yaw,r.yaw))/r.dps for r in available))
            score+=.35*(2-len(available))
        return score,eta,aim,detour

    def _ram_rank(self,own,speed,q,axis,budget,radius,turn_timing):
        """Keep the direct route when either inner hull station is reachable."""
        def aimed(station):
            return self._rank(own,speed,q,None,(),axis,budget,radius,0.,turn_timing,
                              station=station)
        direct=aimed(0.)
        if direct and direct[3]<=.03:
            return direct
        # Both alternatives are inside the waterline, not the tips of
        # an orientation-independent enclosing disc. No alternate ray
        # may skip the same water or path-length checks.
        reach=q.length*.7
        choices=[direct,aimed(reach),aimed(-reach)]
        return min((c for c in choices if c is not None),key=lambda c:c[0],default=None)

    def _steering_solution(self,own,speed,q,side,radius,offset,available,limit,width,height,
                           turn_timing):
        """Compare the two turn tangents to a moving pass, including an astern one.

        Let C be the centre of the entry circle. At the tangent, the ship is
        one radius from C. A selected bank needs the enemy a further signed
        beam away. Solve that triangle for the exit heading, then re-evaluate
        the contact there. Neither the bearing nor the spawn lane vetoes it.
        """
        here=centre(own)
        rel=q.pos-here
        distance=rel.norm()
        course=own.heading_deg
        bearing=rel.bearing()
        forward=unit(course)
        across=rel.dot(unit(course+90.))
        bank=side or 0
        near=bool(side and bank*across>0. and distance<=RELEASE_RANGE_KM and
                  live_pass(own,q,pursuit=True))
        if near:
            # When a launch is already possible, leave the steering axis
            # alone. Fire control still checks the true fan and the lock.
            angle=bearing
            if self.kit and self.water:
                ray,why=nominal_ray(q,here,self.kit,self.water)
                if why:
                    return None
                angle=ray[0]
            if any(r.bears(difference(angle,course)) for r in available):
                slew=max((abs(difference(angle,r.yaw))/r.dps for r in available),default=0.)
                return _Candidate(q,side,here+forward*radius,course,offset,0.,0.,slew,course,True)
        # A small sideways displacement may be enough to expose the other
        # bank. A close crossing with no room calls for a proper turn.
        turn_speed=max(.01,min(speed,max(0.,own.speed_knots*KNOT))*.75+.25*speed)
        def project(seconds):
            # A turn rate is a local observation. Do not extrapolate a
            # turn around the world or chase an intersection off the map.
            t=min(seconds,limit/speed)
            arc=min(t,4.)
            mark=q.at(arc)+q.velocity.rotated(q.turn*arc)*(t-arc)
            return XY(max(self.radius,min(width-self.radius,mark.x)),
                      max(self.radius,min(height-self.radius,mark.north)))
        estimates=[]
        for sign in (-1,1):
            centre_of_turn=here+unit(course+90.)*(sign*radius)
            signed=bank*offset-sign*radius
            initial=intercept(rel,q.velocity,speed,RELEASE_RANGE_KM if side else 0.)
            arrival=None
            epoch=initial if initial is not None else distance/speed
            previous=None
            detour=0.
            # Solve travel_time(target(epoch)) == epoch. A direct iteration
            # can oscillate between a forward pass and a full turn. Never
            # attach the ETA of one branch to the position of the other.
            for _ in range(10):
                dest=project(epoch)
                vec=dest-centre_of_turn
                length=vec.norm()
                if length<=abs(signed)+1.e-6:
                    break
                angle=(vec.bearing()-degrees(asin(signed/length)))%360.
                # Treat a sub-degree correction as a straight entry, avoiding
                # a discontinuity of a whole circle at zero relative bearing.
                sweep=sign*difference(angle,course)
                rotation=radians(0. if abs(sweep)<.5 else sweep%360.)
                linear=sqrt(length*length-signed*signed)
                release=entry_range(offset,side,angle,q,available,self.kit) if side else 0.
                straight=max(0.,linear-release)
                if turn_timing:
                    duration,advance=turn_timing(sign,degrees(rotation))
                    remaining=max(0.,straight+radius*sin(rotation)-advance)
                    travel_time=duration+remaining/speed
                else:
                    travel_time=rotation*radius/turn_speed+straight/speed
                eta=travel_time+detour/speed
                if abs(eta-epoch)<=.125 or q.velocity.norm()<1.e-6:
                    gate=dest-unit(angle+90.)*(bank*offset)-unit(angle)*min(release,linear)
                    direct=(gate-here).norm()
                    if self.water and direct>.05:
                        travel=self.water.route_length(here,gate,self.radius,radius,limit)
                        if travel is None:
                            break
                        detour=travel-direct
                        eta=travel_time+detour/speed
                    if abs(eta-epoch)<=.125 or q.velocity.norm()<1.e-6:
                        if side and self.water and not self.water.clear(gate,dest,.055):
                            break
                        arrival=eta
                        break
                error=eta-epoch
                # A secant step accelerates a long tail chase. Dampen it
                # when the sign changes discontinuously at a turn tangent.
                estimate=epoch+.5*error
                if previous is not None:
                    last,residual=previous
                    if abs(error-residual)>1.e-6:
                        secant=epoch-error*(epoch-last)/(error-residual)
                        if 0.<=secant<=limit/speed and (secant-epoch)*error>0.:
                            estimate=secant
                previous=(epoch,error)
                epoch=estimate
            else:
                continue
            if arrival is None:
                continue
            # A fast departing ship can have no finite straight intercept.
            # Steering towards its last credible position is still preferable
            # to searching the boundary, but earns no imagined firing time.
            if initial is None:
                eta+=limit/speed
            target=gate if detour>.03 else dest-unit(angle+90.)*(bank*offset)
            if (target-here).norm()<.01:
                target=here+unit(angle)*radius
            # An astern point must be entered on the side that was costed.
            # For long turns use an intermediate bearing in the same sense.
            directed=(course+sign*min(120.,degrees(rotation)))%360.
            if rotation<.002:
                directed=angle
            travel_time=max(eta,max((abs(difference(bearing,r.yaw))/r.dps for r in available),default=0.))
            estimates.append(_Candidate(q,side,target,angle,offset,eta,detour,travel_time,
                                        directed,True))
        return min(estimates,key=_Candidate.rank,default=None)

    def _approach(self,own,q,speed,radius,offset,limit,ram,turn_timing,available=()):
        """Price an approach even when a distant final firing pose is unknown.

        Use relative motion to estimate time, but only steer to a verified
        near-term lead on water. No extrapolated position behind an island
        can authorize a shot or an intentional hull contact.
        """
        here=centre(own)
        delta=q.pos-here
        reach=0. if ram else RELEASE_RANGE_KM
        eta=intercept(delta,q.velocity,speed,reach)
        if eta is None:
            return None
        # One local helm horizon. If the enemy is about to meet a bank,
        # progressively shorten the prediction rather than extrapolating
        # the current turn through land for the entire intercept time.
        look=min(PASS_HORIZON,eta)
        for i in range(6):
            arc=min(look,4.)
            aim=q.at(arc)+q.velocity.rotated(q.turn*arc)*(look-arc)
            direct=(aim-here).norm()
            if direct>.01 and (not self.water or not look or
                               self.water.clear(q.pos,aim,q.beam)):
                path=(self.water.route_length(here,aim,self.radius,radius,limit)
                      if self.water else direct)
                if path is not None:
                    break
            look=look*.5 if i<4 else 0.
        else:
            return None
        direction=(aim-here).bearing()
        change=difference(direction,own.heading_deg)
        angle=radians(abs(change))
        turn=radius*angle/speed
        progress=radius*sin(angle)
        if turn_timing and abs(change)>=.5:
            turn,progress=turn_timing(1 if change>0. else -1,abs(change))
        remaining=delta+q.velocity*turn-unit(direction)*progress
        after=intercept(remaining,q.velocity,speed,reach)
        if after is None:
            return None
        seconds=max(eta,turn+after)+(path-direct)/speed
        # Reaching range is an optimistic bound. Reserve one turn
        # radius for the still unresolved fan / final approach.
        cost=seconds+radius/speed
        if q.kind=='Destroyer':
            cost+=radius*(angle-sin(angle))/speed
        if available and self.kit and self.water and seconds<=PASS_HORIZON:
            # The centre of a nearby contact can be easy to reach on an
            # already empty side. Price the unserved part of the lead arc
            # against the actual remaining tubes, without double counting
            # the turn to the approach bearing.
            ray,_=nominal_ray(q,here,self.kit,self.water)
            if ray:
                # Use the bearing *after* the approach turn. Subtracting
                # absolute angles treats a turn away as progress toward
                # the closest aft arc on the opposite side.
                az=difference(ray[0],direction)
                gap=min(0. if r.bears(az) else min(abs(difference(az,r.side*a)) for a in r.sector)
                        for r in available)
                residual=radians(gap)
                cost+=radius*(residual-sin(residual))/speed
        if self.focus==q.id:
            cost-=min(1.5,.1*seconds+.4)
        return _Candidate(q,None,aim,direction,offset,seconds,path-direct,cost,direction,
                          routing_only=True)

    def _continuation(self,here,forward,objective,radius,width,height):
        # Losing sight of the last contact near an edge does not make the
        # spawn line relevant again. Turn back through the area of contact.
        if not self.engaged:
            return objective
        if self.last_contact:
            _,point=self.last_contact
            if (point-here).norm()>radius:
                return point
        middle=XY(width*.5,height*.5)
        return middle if (middle-here).norm()>radius else here+forward*(radius*2.)

    def choose(self, own, speed, targets, inventory, racks, objective, now, *, width, height,
               lane=None, continuing_contact=None, final_offset=None, turn_timing=None):
        here=centre(own)
        forward=unit(own.heading_deg)
        sides=inventory.sides(racks)
        phase='ram' if inventory.ram else 'pass' if sides else 'approach'
        if self.phase=='ram' and not inventory.ram:
            self.focus=self.side=self.encounter_heading=self.last_seen=None
        previous_phase,self.phase=self.phase,phase
        radius=self.turn_radius or (lane.radius if lane else .74)
        leg=lane.leg if lane else min(width,height)*.25
        # Bounded only by the map. The opening leg provides a competing
        # search time, not a permanent reach limit for subsequent encounters.
        limit=2.*hypot(width,height)
        self.engaged=self.engaged or bool(inventory.spent or inventory.ram or inventory.discharged_once)
        choices=[];routes=[];approaches=[];denied={}
        def reject(target,reason):
            denied[str(target.id)]=reason
            if self.last_seen and self.last_seen[0]==target.id:
                self.last_seen=None
        for q in targets:
            rel=q.pos-here
            distance=rel.norm()
            if distance<.001 or q.heading is None or q.kind not in LARGE|{'Cruiser','Destroyer'}:
                reject(q,'no_surface_track')
                continue
            minor=q.kind=='Destroyer'
            along=rel.dot(forward)
            if distance<=RELEASE_RANGE_KM+radius:
                self.engaged=True
            # Never waive traffic checks for a small ship or for a missing
            # track. Navigation can still approach a recently spotted ship.
            if (inventory.ram and previous_phase=='ram' and self.focus==q.id and
                    not minor and q.tracked and continuing_contact and
                    distance<radius+q.length+self.radius):
                # The bow or stern can still sweep through the current
                # contact after its centre has crossed our beam. Require
                # an actual short-horizon hull intersection, not a bearing.
                due=continuing_contact(q)
                if due is not None:
                    seconds,helm=due
                    self.audit={'contactIn':seconds,'eta':seconds,'ranked':1,'helm':helm}
                    return Order('ram',q,None,here+forward*distance,'coast_to_contact',
                                 contact_helm=helm)
            axis=self.encounter_heading if self.focus==q.id else None
            head_on=meeting(own,q,axis)
            axis=own.heading_deg if axis is None else axis
            if abs(rel.dot(unit(axis+90.)))>RELEASE_RANGE_KM:
                axis=rel.bearing()
            bank_options=(None,) if inventory.ram else (tuple(sorted(sides)) or SIDES)
            offset=pass_offset(q)
            tightened=False
            if (not minor and not inventory.ram and len(sides)==1 and self.radius and
                    inventory.spent and (inventory.spent | inventory.ready)=={r.key for r in racks}):
                from .fleet_motion import hull_capsule
                minimum=self.radius+sum(hull_capsule(q.parameter))+.14
                offset=max(.62,minimum+.35*speed)
                if final_offset and self.kit and q.velocity.dot(forward)<0.:
                    chosen=final_offset(q,axis,bank_options[0],offset,minimum)
                    tightened=chosen<offset
                    offset=chosen
            through=None
            abeam=None
            if head_on and sides:
                # An intervening destroyer is a real opportunity when it
                # crosses a loaded bank on our present course. Do not turn
                # away from the following, opposite-bank pass to pursue it.
                crossing=along/max(.01,speed-q.velocity.dot(forward))
                abeam=(q.at(min(crossing,16.))-here).dot(unit(own.heading_deg+90.))
                if (self.radius+q.length+.14<abs(abeam)<RELEASE_RANGE_KM and
                        crossing<=16. and (1 if abeam>0. else -1) in sides):
                    through=1 if abeam>0. else -1
            found=False
            direct_pass=False
            if q.tracked and not (minor and inventory.ram):
                for side in bank_options:
                    available=tuple(r for r in racks if r.side==side and r.key in inventory.ready and r.ready)
                    fast=(head_on or inventory.ram and along>0 and
                          (q.velocity.dot(rel)<=0. or overtaken_on_course(own,q)))
                    score=None
                    if fast:
                        if inventory.ram:
                            score=self._ram_rank(own,speed,q,axis,leg,radius,turn_timing)
                        else:
                            score=self._rank(own,speed,q,side,available,axis,leg,radius,offset,turn_timing)
                    if score is not None:
                        value,eta,aim,detour=score
                        candidate=_Candidate(q,side,aim,axis,offset,eta,detour,value)
                    else:
                        candidate=self._steering_solution(own,speed,q,side,radius,offset,
                                                          available,limit,width,height,turn_timing)
                    if candidate is None:
                        continue
                    value=candidate.cost
                    if minor and side!=through:
                        # The outbound leg is already priced by _rank or the
                        # tangent solver. Charge only lost onward progress
                        # when realigning. Crossing the natural-pass margin
                        # by centimetres must not incur a whole U-turn.
                        if abeam is not None and not candidate.pursuit:
                            signed=side*abeam
                            lateral=max(0.,self.radius+q.length+.14-signed,signed-RELEASE_RANGE_KM)
                            correction=atan2(lateral,max(radius,speed*crossing))
                        else:
                            direction=candidate.course
                            if direction is None:direction=(candidate.aim-here).bearing()
                            correction=radians(abs(difference(direction,own.heading_deg)))
                        value+=radius*(correction-sin(correction))/speed
                    if q.id==self.focus:
                        value-=min(1.5,.1*candidate.eta+.4)
                        if side==self.side:value-=.45
                    if minor and side==through and head_on and not candidate.pursuit:
                        # The weapon takes a natural crossing without pulling
                        # the helm off its forward transit to the next ship.
                        destination=objective
                        if ((destination-here).dot(forward)<radius or
                                abs((destination-here).dot(unit(own.heading_deg+90.)))>radius):
                            destination=here+forward*max(radius,distance)
                        candidate=replace(candidate,aim=destination,course=own.heading_deg)
                    choices.append(replace(candidate,cost=value,tightened=tightened))
                    found=True
                    # A direct bank-specific pass inside this rollout already
                    # solves the approach. A second course to the same hull's
                    # centre measures time to range only and can put a target
                    # on an empty bank. Keep it for distant or indirect legs.
                    if (side and available and head_on and not candidate.pursuit and
                            candidate.detour<=.03 and candidate.eta<=PASS_HORIZON):
                        direct_pass=True
            # An exact but very late crossing does not cancel an earlier
            # approach to the same ship. Otherwise an intermittent tangent
            # at 200 s makes an ordinary 60 s route blink out of the ranking.
            if (q.tracked and distance>RELEASE_RANGE_KM and not direct_pass and
                    not (inventory.ram and (minor or found))):
                usable=tuple(r for r in racks if r.ready and r.key in inventory.ready)
                approach=self._approach(own,q,speed,radius,offset,limit,inventory.ram,turn_timing,usable)
                if approach is not None:
                    approaches.append(approach)
                    if not found:
                        denied[str(q.id)]='approach_only'
                    continue
            if not found:
                # No immediate launch gate is a reason to approach or change
                # bank. A missing track must never trigger a weapon action.
                reach=self.water.route_length(here,q.pos,self.radius,radius,limit) if self.water else distance
                if reach is not None:
                    turn=radians(abs(difference(rel.bearing(),own.heading_deg)))
                    seconds=(reach+radius*(turn-sin(turn)))/speed
                    routes.append(_Candidate(q,None,q.pos,rel.bearing(),offset,seconds,
                                             reach-distance,seconds+radius/speed,rel.bearing(),
                                             routing_only=True))
                reject(q,'approach_only' if reach is not None else 'no_water_route')
        self.audit={'rejected':denied,'ranked':len(choices),'routes':len(routes)+len(approaches),
                    'approaches':[(a.target.id,round(a.cost,2)) for a in approaches]}
        choices=self._return_costs(choices+approaches,own,speed,radius)
        # For an isolated first spot, continuing down the birth lane may be
        # faster than crossing the map. Once committed, always steer toward
        # the best reachable contact, even if all of them now lie astern.
        pick=min(choices or routes,key=_Candidate.rank,default=None)
        if pick is not None and not self.engaged:
            corridor=(lane is None or lane.encounter(here,pick.target,speed,RELEASE_RANGE_KM))
            line_cost=(leg+(2.*radius if corridor else 0.))/speed
            if pick.cost>line_cost and self.focus!=pick.target.id:
                self.audit['scoutInsteadOf']=pick.target.id
                pick=None
        if pick is not None:
            if not pick.routing_only and len(sides)==2 and not inventory.spent and not inventory.pending:
                pick=self._first_bank(choices,pick,speed,radius)
            q,side,aim=pick.target,pick.side,pick.aim
            self.focus=q.id
            self.side=side
            self.encounter_heading=pick.axis
            self.last_seen=None
            self.last_contact=(q.id,q.pos)
            self.audit.update(eta=round(pick.eta,2),detourKm=round(pick.detour,3),
                              choices=[(r.target.id,r.side,round(r.cost,2))
                                       for r in sorted(choices,key=_Candidate.rank)[:5]])
            if pick.routing_only:
                self.audit['approachTarget']=q.id
                reason='spent_seek_large' if inventory.ram else 'close_range_route'
                return Order('search',None,None,aim,reason,course=pick.course)
            if inventory.ram:
                return Order('ram',q,None,aim,'earliest_large_intercept',course=pick.course)
            until=now+min((aim-here).norm(),radius)/speed
            self.last_seen=(q.id,until,aim)
            reason=('initial_or_partial_reload' if not sides else
                    'rearmed_during_pursuit' if inventory.discharged_once else
                    'closing_intercept' if pick.pursuit else
                    'opportunity_on_course' if q.kind=='Destroyer' and pick.course is not None else
                    'incoming_launcher_available')
            following=None
            if (phase=='pass' and len(sides)==2 and not pick.pursuit and pick.detour<=.03
                    and pick.eta<=12. and side):
                # Reuse this frame's ranked intercepts. A route-only
                # estimate or a return turn cannot establish the next gate.
                next_leg=min((v for v in choices if v.target.id!=q.id and v.side==-side
                              and not v.routing_only and v.detour<=.03
                              and (not v.pursuit or self.transfer_pair==(q.id,side,v.target.id))
                              and v.eta>pick.eta and v.target.tracked and v.target.hp),
                             key=_Candidate.rank,default=None)
                if next_leg and turn_timing:
                    leg=next_leg.aim-here
                    if leg.dot(forward)>radius:
                        turn=difference(leg.bearing(),own.heading_deg)
                        budget=turn_timing(1 if turn>0. else -1,abs(turn))[0]
                        # Start as late as possible for a continuous
                        # transfer. Do not hard-code a time or map heading.
                        if pick.eta<=budget+.5 or self.transfer_pair==(q.id,side,next_leg.target.id):
                            following=next_leg
            return Order(phase,q,side,aim,reason,pick.offset,course=pick.course,
                         tightened=pick.tightened,following=following,encounter_axis=pick.axis)
        if self.last_seen is not None and not inventory.ram:
            _,until,point=self.last_seen
            if now<until and (point-here).dot(forward)>.35:
                return Order('search',None,None,point,'forward_contact_gap')
        self.focus=self.side=self.encounter_heading=self.last_seen=None
        point=self._continuation(here,forward,objective,radius,width,height)
        return Order('search',None,None,point,'spent_seek_large' if inventory.ram else 'seek_oncoming')
