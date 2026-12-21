"""State and target rules for a forward pass followed by a deliberate collision.

Visibility and actuator authorization are checked separately by the runtime.
All distances are map km; all velocities are map km per simulation second.
"""
from dataclasses import dataclass
from math import sqrt
from threading import RLock

from .knife_geometry import Contact, XY, unit, centre, difference

PORT, STARBOARD = -1, 1
SIDES = (PORT, STARBOARD)
READY, WORK, RELOAD, DESTROYED = 1, 2, 3, 8
LARGE = frozenset(('Battleship','AirCarrier'))
# A forward encounter may be oblique. Merely crossing our track at 90°
# (or our being faster than a fleeing enemy) does not qualify.
MAX_APPROACH_COS = -.5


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

    @property
    def ready(self):
        return self.state == READY and self.hp > 0 and self.status == 0

    def bears(self, angle, pad=0.):
        a = self.side*difference(angle,0.)
        return self.sector[0]+pad < a < self.sector[1]-pad


@dataclass(frozen=True)
class Inventory:
    ready: frozenset
    spent: frozenset
    disabled: frozenset
    pending: tuple
    ram: bool
    generation: int

    def sides(self, racks):
        return {r.side for r in racks if r.ready and r.key in self.ready}


class Salvos:
    """One ledger per battle. Initial loading or a disappearing marker is not a shot."""
    def __init__(self, layout):
        self.layout = dict(layout)
        if len(self.layout) != 4 or any(list(self.layout.values()).count(s)!=2 for s in SIDES):
            raise ValueError('four identified launchers required')
        self.lock = RLock()
        self.last = -1.
        self.pending = None
        self.spent = set()
        self.ready = set()
        self.broken = set()
        self.generation = 0
        self.ram = False
        self.events = []

    def snapshot(self):
        with self.lock:
            return Inventory(frozenset(self.ready), frozenset(self.spent), frozenset(self.broken),
                             self.pending[1] if self.pending else (), self.ram, self.generation)

    def drain(self):
        with self.lock:
            events,self.events=self.events,[]
            return events

    def interrupt(self):
        """A manual or interrupted click cannot inherit a later reload receipt."""
        with self.lock:
            if self.pending is not None:
                start, keys, unused = self.pending
                self.events.append(dict(kind='knife_ack_unresolved',at=start,racks=keys,
                                        reason='owner_changed'))
                self.pending=None

    def submitted(self, when, candidates, target):
        """Record only after a complete, scoped click. Never guess rack order."""
        with self.lock:
            keys=tuple(sorted(set(candidates)))
            if (self.pending or not keys or not set(keys)<=self.ready or
                    len({self.layout[k] for k in keys})!=1 or when<self.last):
                raise ValueError('salvo is not available')
            self.pending=(when,keys,target)
            self.events.append(dict(kind='knife_release_pending',at=when,target=target,racks=keys))

    def observe(self, when, racks):
        with self.lock:
            if when <= self.last or len(racks)!=len(self.layout) or {r.key:r.side for r in racks}!=self.layout:
                return self.snapshot()
            self.last=when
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
                    self.events.append(dict(kind='knife_reload_confirmed',at=when,launcher=key,
                                            target=target,side=self.layout[key],delay=when-start))
                elif len(confirmed)>1 or when-start>1.5:
                    self.events.append(dict(kind='knife_ack_unresolved',at=when,racks=keys,
                                            reason='ambiguous' if len(confirmed)>1 else 'timeout'))
                    self.pending=None
            # Broken, temporarily unavailable and unseen launchers are not shots.
            # Keep the receipts, but suspend collision permission if a control
            # state no longer positively identifies the all-reloading phase.
            complete=(self.pending is None and self.spent==self.layout.keys() and
                      all(r.state==RELOAD and r.hp>0 for r in racks))
            if not complete and self.ram:
                self.generation+=1
                self.ram=False
            if complete and not self.ram:
                self.ram=True
                self.events.append(dict(kind='knife_all_spent',at=when,confirmed=sorted(self.spent)))
            return self.snapshot()


def intercept(relative, velocity, speed):
    """Earliest positive time to contact a translating centre."""
    a=speed*speed-velocity.dot(velocity)
    b=relative.dot(velocity)
    c=relative.dot(relative)
    if c<1.e-12:
        return 0.
    discriminant=b*b+a*c
    if speed<=0 or discriminant<0:
        return None
    # c/(sqrt(D)-b) avoids loss of significance for a fast incoming target.
    divisor=sqrt(discriminant)-b
    return c/divisor if divisor>1.e-10 else None


def meeting(own, target):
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
    return (approach.dot(rel)<0 and unit(target.heading).dot(rel)<0 and
            approach.dot(unit(own.heading_deg))<=MAX_APPROACH_COS*speed)


@dataclass(frozen=True)
class Order:
    phase: str
    target: Target | None
    side: int | None
    aim: XY
    reason: str


class PassPolicy:
    def __init__(self):
        self.focus=None
        self.side=None
        self.passed={}
        self.phase=None
        self.last_seen=None

    def reset(self):
        self.__init__()

    def choose(self, own, speed, targets, inventory, racks, objective, now, *, width, height):
        here=centre(own)
        forward,right=unit(own.heading_deg),unit(own.heading_deg+90.)
        sides=inventory.sides(racks)
        # Changing sides is allowed. An empty side must never anchor the camera.
        if inventory.ram:
            self.phase='ram'
            self.side=None
            self.last_seen=None
            big=[q for q in targets if q.kind in LARGE]
            candidates=big or [q for q in targets if q.kind=='Cruiser']
            if candidates:
                closest=min(candidates,key=lambda q:((q.pos-here).norm(),q.id))
                self.focus=closest.id
                hit=intercept(closest.pos-here,closest.velocity,speed)
                lead=hit if hit is not None else (closest.pos-here).norm()/speed
                return Order('ram',closest,None,closest.at(min(lead,18.)),'nearest_large_after_all_reloads')
            self.focus=None
            return Order('search',None,None,objective,'spent_seek_large')

        if self.phase=='ram':
            self.focus=None
        self.phase='attack'
        candidates=[]
        for q in targets:
            rel=q.pos-here
            distance=rel.norm()
            along=rel.dot(forward)
            if along<=0 or (q.tracked and q.velocity.dot(rel)>.002*distance):
                if q.heading is not None:
                    self.passed.setdefault(q.id,q.heading)
                if self.last_seen and self.last_seen[0]==q.id:
                    self.last_seen=None
                continue
            if not meeting(own,q):
                if self.last_seen and self.last_seen[0]==q.id:
                    self.last_seen=None
                continue
            rejected=self.passed.get(q.id)
            if rejected is not None:
                # A ship must turn back into a real new encounter. Turning
                # our own bow around or a noisy position update cannot revive it.
                if abs(difference(q.heading,rejected))<45.:
                    continue
                self.passed.pop(q.id,None)
            closing=max(.012,speed*along/distance-q.velocity.dot(rel)/distance)
            eta=max(0.,distance-1.25)/closing
            # Beam offset is a desired passing line, never a change of bearing
            # to a receding enemy. Preserve a spare side for another oncoming ship.
            cross=rel.dot(right)
            available=sides if sides else SIDES
            for side in available:
                count=sum(r.ready and r.side==side and r.key in inventory.ready for r in racks)
                # If the opposite flank cannot physically be presented before
                # the pass, leave this contact to the other available side.
                if distance<2.8 and side*cross<-.10:
                    continue
                scale=max(.62,min(1.10,2.9*q.length+.23))
                t=min(18.,max(0.,(along-.25)/max(.02,speed-q.velocity.dot(forward))))
                destination=q.at(t)-right*(side*scale)
                crossing_cost=abs(cross-side*scale)/speed
                value=eta+.42*crossing_cost-.7*count
                if q.id==self.focus:
                    value-=max(.7,min(3.,.2*eta))
                    if side==self.side:value-=1.2
                candidates.append((value,q.id,-side,q,side,destination))
        if candidates:
            _,_,_,q,side,aim=min(candidates,key=lambda v:v[:3])
            self.focus=q.id
            self.side=side
            self.last_seen=(q.id,now,aim)
            return Order('pass' if sides else 'approach',q,side,aim,
                         'incoming_launcher_available' if sides else 'initial_or_partial_reload')
        self.focus=self.side=None
        # Never go back to finish a miss. Short visibility gaps only allow a
        # still-forward point; no weapon action against unobserved contacts.
        if self.last_seen is not None:
            _,stamp,point=self.last_seen
            if now-stamp<4 and (point-here).dot(forward)>.35:
                return Order('search',None,None,point,'forward_contact_gap')
        self.last_seen=None
        if (objective-here).dot(forward)<.4:
            ahead=here+forward*4.
            if .8<ahead.x<width-.8 and .8<ahead.north<height-.8:
                objective=ahead
        return Order('search',None,None,objective,'seek_oncoming')
