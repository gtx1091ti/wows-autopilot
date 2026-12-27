"""Chronological, battle-scoped gun and round tracking for WoWS.

All event times are in the temporary replay's clock. The ledger accepts
current contact bindings from the caller, never guesses allegiance from a
ship class or ammunition ID and never sends an order to the battle solver.
"""
from __future__ import annotations

from collections import Counter, OrderedDict, deque
from dataclasses import dataclass
import math
import struct

from .artillery_packets import METRES, UNKNOWN_BARREL, Round, batch, gun_event
from .enemy_battery import Battery, delta, profiles
from .shell_contact import Motion, Pose, Surface, approach, first_surface, measured_hull
from .shell_path import ShellPath

# The original serverTimeLeft conversion is a separate comparison, not
# used as the trajectory clock. A 131 packet is seen slightly after contact.
TERMINAL_LAG_S = .067
NEAR_M = 1500.
MAX_ACTIVE = 768
MAX_CONTACTS = 64
MAX_EVENTS = 1024


@dataclass(frozen=True, slots=True)
class Contact:
    uid: str
    vehicle: int
    parameter: int
    kind: str
    enemy: bool
    alive: bool = True


class MotionHistory:
    """Only backward differences on received positions, including turn rate."""
    def __init__(self):
        self.points = deque(maxlen=96)

    def push(self, clock, pose):
        if self.points:
            dt = clock-self.points[-1][0]
            if dt < 0:
                return
            if dt == 0:
                self.points[-1] = (clock,pose)
                return
            if dt > 1.5:
                self.points.clear()
        self.points.append((clock,pose))

    def at(self, clock):
        if len(self.points)<2:
            return None
        t,now = self.points[-1]
        if not 0 <= clock-t <= 1.5:
            return None
        at,old = self.points[0]
        for stamp,point in reversed(self.points):
            if stamp <= t-.85:
                at,old = stamp,point
                break
        dt = t-at
        if dt < .20:
            return None
        vx,vz = (now.x-old.x)/dt,(now.z-old.z)/dt
        rate = delta(now.heading,old.heading)/dt
        if not (math.hypot(vx,vz) < 220 and abs(rate)<15):
            return None
        # Centre measured velocity on the sampling interval. Propagate to
        # the observation time even when the replay was buffered.
        a = math.radians(rate)*dt*.5
        sin,cos = math.sin(a),math.cos(a)
        m = Motion(now,vx*cos+vz*sin,vz*cos-vx*sin,rate)
        s = clock-t
        if not s:
            return m
        a = math.radians(rate)*s
        sin,cos = math.sin(a),math.cos(a)
        return Motion(m(s),m.vx*cos+m.vz*sin,m.vz*cos-m.vx*sin,rate)


@dataclass(slots=True)
class Flight:
    shot: Round
    uid: str | None
    role: str
    arc: ShellPath | None
    surface: Surface | None
    issued: dict | None = None

    def relative(self, now, pose_at, hull):
        """Compare a proposed path even when first terrain contact is unsure."""
        if self.arc is None or pose_at is None or now<self.shot.clock:
            return None
        return approach(self.arc,Surface('water',self.arc.sea),pose_at,
                        age_s=now-self.shot.clock,hull=hull)

    def forecast(self, now, pose_at=None, hull=None, allies=()):
        if self.arc is None:
            return None
        arc, stop = self.arc,self.surface
        state = self.relative(now,pose_at,hull)
        eta = self.shot.clock+arc.sea.time_s-now
        if eta < 0:
            return None
        point = stop.point
        kind = stop.kind
        record = {}
        if self.surface.kind=='terrain':
            record['terrain_candidate_m'] = xyz(arc.point(point))
        if state is not None:
            record.update(miss_m=round(state.distance_m,2),pass_s=round(state.time_s,3),
                          pass_height_m=round(state.nearest.height_m,2))
            candidate = state.intercept
            if state.waterline_m is not None:
                record['possible_wet_path_m']=state.waterline_m
            if candidate is not None and candidate.distance_m < point.distance_m:
                point,kind = candidate,'hull_envelope'
                record['contact']='own'
                record['model']=state.model
        # A friendly ship can intercept the ray before the own ship or
        # before a projected splash. It is a candidate, never guaranteed
        # cover. Keep the independent own-ship clearance in either case.
        for uid,motion,volume in allies:
            if not volume or not motion:
                continue
            limit = max(0.,point.time_s-(now-self.shot.clock))
            along,across = arc.project(motion.pose.x,motion.pose.z)
            reach = volume.half_length + limit*math.hypot(motion.vx,motion.vz)
            if along < -reach or along > point.distance_m+reach or abs(across)>reach:
                continue
            check = self.relative(now,motion,volume)
            if check and check.intercept and check.intercept.distance_m < point.distance_m:
                point,kind = check.intercept,'ally_envelope'
                record['contact']=uid
                record['model']=check.model
        if (state is not None and kind in ('terrain','ally_envelope')
                and state.nearest.distance_m > point.distance_m):
            # Both a fitted coastal shelf and a moving friendly hull can
            # give false cover. Keep the threatened branch independent.
            # Closest horizontal approach is not an impact in its own right.
            alt = state.intercept or arc.sea
            record['if_clear'] = dict(hull=state.intercept is not None,model=state.model,
                                      point_m=xyz(arc.point(alt)),clock=round(self.shot.clock+alt.time_s,5),
                                      eta_s=round(self.shot.clock+alt.time_s-now,3),
                                      arrival_deg=round(-alt.physical_tangent_deg,4))
            record['possible_exposure']=state.intercept is not None or state.waterline_m is not None
        contact = self.shot.clock+point.time_s
        record.update(kind=kind,point_m=xyz(arc.point(point)),eta_s=round(contact-now,3),
                      clock=round(contact,5), tangent_deg=round(point.tangent_deg,4),
                      arrival_deg=round(-point.physical_tangent_deg,4))
        return record

    def describe(self, now, with_curve=False):
        s = self.shot
        r = dict(s.source_fields(),id=self.uid,role=self.role,mount=s.mount,
                 observed_age_s=round(now-s.clock,4), late=s.barrel==UNKNOWN_BARREL,
                 pitch_deg=round(math.degrees(s.pitch),5))
        if self.arc is None:
            r['geometry']='unavailable'
            return r
        arc = self.arc
        point = self.surface.point
        r.update(bearing_deg=round(arc.bearing,5), launch_tangent_deg=round(arc.start.physical_tangent_deg,5),
                 apex_m=xyz(arc.point(arc.apex)),sea_m=xyz(arc.point(arc.sea)),
                 sea_s=round(arc.sea.time_s,5), sea_angle_deg=round(-arc.sea.physical_tangent_deg,4),
                 surface=self.surface.kind,grid_m=self.surface.resolution_m,
                 static_m=xyz(arc.point(point)), static_s=round(point.time_s,5))
        if with_curve:
            r['path']=arc.knots()
        return r


def xyz(point):
    return [round(v,3) for v in point]


def exposure_point(estimate):
    """Point to check for own exposure, decided before any terminal receipt.

    Keep the physical first obstacle in the forecast. A potential contact
    on the far side is an additional hazard, not proof the obstacle vanished.
    """
    if estimate and estimate.get('possible_exposure') and estimate.get('if_clear'):
        return estimate['if_clear']
    return estimate


class FireLedger:
    """One instance per game. The owner of a shell is keyed by vehicle, not name."""
    def __init__(self, own, *, field=None, hull=None, profile=None, near_m=NEAR_M):
        if type(own) is not int or own<=0 or not 0<near_m<=5000:
            raise ValueError('invalid observation identity or radius')
        self.own = own
        self.profile = profiles() if profile is None else profile
        self.field = field
        self.hull = hull
        self.near_m = near_m
        self.history = MotionHistory()
        self.enemies = {}
        self.friendly = {own}
        self.allies = {}
        self.positions = {}
        self.current = set()
        self.rounds = OrderedDict()
        self.retired = OrderedDict()
        self.unbound = deque(maxlen=MAX_EVENTS)
        self.events = deque(maxlen=MAX_EVENTS)
        self.stats = Counter()
        self.at = None

    def bind(self, contacts, now):
        """Use only verified vehicle and UI bindings for this battle."""
        seen = set()
        uids = set()
        if not math.isfinite(now) or len(contacts)>MAX_CONTACTS:
            raise ValueError('invalid fire control epoch')
        for contact in contacts:
            if (not contact.uid or contact.uid in uids or contact.vehicle in seen or
                    type(contact.vehicle) is not int or contact.vehicle<=0 or
                    type(contact.parameter) is not int or contact.parameter<=0 or
                    type(contact.enemy) is not bool or type(contact.alive) is not bool):
                raise ValueError('ambiguous contact')
            seen.add(contact.vehicle)
            uids.add(contact.uid)
            vehicle = contact.vehicle
            if not contact.enemy:
                if vehicle in self.enemies:
                    raise ValueError('ownership changed')
                self.friendly.add(vehicle)
                if vehicle != self.own and contact.alive:
                    if vehicle in self.allies and self.allies[vehicle][0]!=contact:
                        raise ValueError('friendly binding changed')
                    if vehicle not in self.allies:
                        spec=self.profile['ships'].get(str(contact.parameter))
                        size=spec.get('hull_m') if spec and spec['kind']==contact.kind else None
                        if size:
                            self.allies[vehicle]=(contact,MotionHistory(),measured_hull(contact.parameter,self.profile))
                elif not contact.alive:
                    self.allies.pop(vehicle,None)
                continue
            if vehicle in self.friendly:
                raise ValueError('own or allied projectile mismatch')
            previous = self.enemies.get(vehicle)
            if previous is not None and (previous.uid!=str(contact.uid)
                    or previous.parameter!=contact.parameter or previous.kind!=contact.kind):
                raise ValueError('vehicle changed inside battle')
            if previous is None:
                spec = self.profile['ships'].get(str(contact.parameter))
                previous = Battery(contact.uid,vehicle,contact.parameter,contact.kind,spec)
                self.enemies[vehicle] = previous
            if contact.alive:
                previous.visible,previous.last_seen = True,now
            else:
                previous.lose_contact()
        if len(self.enemies)+len(self.friendly) > MAX_CONTACTS:
            raise ValueError('too many bindings')
        for vehicle in tuple(self.allies):
            if vehicle not in seen:
                del self.allies[vehicle]
        for vehicle,b in self.enemies.items():
            if vehicle not in seen and b.visible:
                b.lose_contact()
        self.current = {s.vehicle for s in contacts if s.enemy and s.alive}
        # A long-range projectile can be replicated before the owner
        # appears in an observed frame. Its geometry is already available.
        # Attribute it only when this battle proves the vehicle mapping.
        for _ in range(len(self.unbound)):
            stamp,vehicle,what,data = self.unbound.popleft()
            if vehicle in self.friendly:
                if what=='round':
                    self.rounds.pop(data.key,None)
                continue
            if now-stamp > (35. if what=='round' else 2.5):
                self.stats['unresolved_'+what] += 1
                continue
            actor = self.enemies.get(vehicle)
            if not actor or not actor.visible:
                self.unbound.append((stamp,vehicle,what,data))
            elif what == 'round':
                role = self._attribute(data,actor)
                active = self.rounds.get(data.key)
                if active:
                    active.uid,active.role = actor.uid,role
                self._log('source_confirmed',clock=now,vehicle=vehicle,id=actor.uid,
                          sid=data.serial,role=role,spawn_clock=stamp)
            else:
                self._gun(actor,what,data,stamp)

    def _defer(self, stamp, vehicle, what, data):
        if len(self.unbound)==self.unbound.maxlen:
            self.stats['deferred_overflow'] += 1
        self.unbound.append((stamp,vehicle,what,data))

    def _log(self, kind, **receipt):
        if len(self.events)==self.events.maxlen:
            self.stats['event_overflow'] += 1
        self.events.append(dict(event=kind,**receipt))

    def drain(self):
        items = list(self.events)
        self.events.clear()
        return items

    def _drop(self, key, now):
        self.rounds.pop(key,None)
        self.retired[key] = now
        if len(self.retired)>MAX_ACTIVE*2:
            self.retired.popitem(last=False)

    def _attribute(self, shot, shooter):
        role, is_new = shooter.projectile(shot)
        self.stats[role+'_rounds'] += 1
        if is_new:
            self._log('fired',vehicle=shot.owner,clock=shot.clock,mounts=[shot.mount],
                      id=shooter.uid,evidence='round')
        return role

    def _received(self, shot, now):
        if shot.owner in self.friendly:
            return
        if shot.key in self.rounds or shot.key in self.retired:
            self.stats['duplicate_rounds'] += 1
            return
        shooter = self.enemies.get(shot.owner)
        if shooter:
            role = self._attribute(shot,shooter)
        else:
            role = 'unbound'
            self.stats['before_binding'] += 1
            self._defer(shot.clock,shot.owner,'round',shot)
        if len(self.rounds)>=MAX_ACTIVE:
            self._drop(next(iter(self.rounds)),now)
            self.stats['flight_overflow'] += 1
        ammo = self.profile['shells'].get(str(shot.ammo))
        arc = surface = None
        if ammo:
            try:
                arc = ShellPath(shot,ammo)
                surface = first_surface(arc,self.field)
            except (ValueError, ArithmeticError, IndexError, TypeError):
                if arc is not None:
                    surface = Surface('unverified',arc.sea)
                    self.stats['map_errors'] += 1
        if arc is None:
            self.stats['unresolved_geometry'] += 1
        self.rounds[shot.key] = Flight(shot,shooter.uid if shooter else None,role,arc,surface)

    def _finished(self, end, now):
        active = self.rounds.get(end.key)
        if not active:
            if end.owner in self.enemies and end.key not in self.retired:
                self.stats['unmatched_ends'] += 1
            return
        if end.clock < active.shot.clock:
            self.stats['early_ends'] += 1
            return
        self._drop(end.key,now)
        self.stats['matched_ends'] += 1
        if active.issued is None:
            # Both packets were in a single delivered batch. Archive the
            # round but never claim a prediction issued before this result.
            self._log('round',**active.describe(now),prediction=None,terminal_on_arrival=True)
            self.stats['terminal_on_arrival'] += 1
        receipt = dict(vehicle=end.owner,id=active.uid,sid=end.serial,hit_type=end.hit_type,
                       clock=end.clock,point_m=end.point,spawn_clock=active.shot.clock)
        if end.terminal:
            receipt['terminal']=end.terminal
        if active.issued:
            guess = active.issued
            receipt['horizontal_error_m'] = round(math.hypot(guess['point_m'][0]-end.point[0],
                                                            guess['point_m'][2]-end.point[2]),3)
            receipt['time_error_s'] = round(guess['clock']+TERMINAL_LAG_S-end.clock,4)
        if active.arc:
            s,w = active.arc.project(end.point[0],end.point[2])
            receipt['cross_track_m'] = round(w,4)
            if end.point[1]<0 and s>active.arc.sea.distance_m:
                receipt['past_projected_sea_m']=round(s-active.arc.sea.distance_m,4)
            if 0<=s<=active.arc.arc_end:
                p = active.arc.at(s)
                receipt['height_error_at_observed_distance_m'] = round(p.height_m-end.point[1],4)
                receipt['reconstructed_arrival_deg'] = round(-p.physical_tangent_deg,4)
        self._log('end',**receipt)

    def _gun(self,actor,what,data,stamp):
        fired = actor.observe(what,data,stamp)
        if fired:
            self._log('fired',vehicle=actor.vehicle,id=actor.uid,clock=stamp,mounts=list(fired),evidence='mask')
        if what == 'sync':
            self._log('sync',vehicle=actor.vehicle,id=actor.uid,clock=stamp,mount=data[0],local_deg=data[1],
                      pitch_raw_deg=data[2],alive=data[3],reload_raw=data[4])
        if what in ('aim','appear'):
            self._log('aim',vehicle=actor.vehicle,id=actor.uid,clock=stamp,aim=actor.target(stamp),
                      word=data,initial=what=='appear')

    def _consume(self, p, now):
        if p.kind==4 and len(p.payload)==4:
            vehicle=struct.unpack('<I',p.payload)[0]
            if vehicle in self.enemies:
                self.enemies[vehicle].lose_contact()
                self.positions.pop(vehicle,None)
            if vehicle in self.allies:
                self.allies.pop(vehicle)
            # A subsequent reappearance must not revive a deferred yaw.
            self.unbound=deque((row for row in self.unbound if row[1]!=vehicle
                                or row[2]=='round'),maxlen=MAX_EVENTS)
            return
        if p.kind == 44 and len(p.payload)==32:
            v,parent,x,_,z,yaw,_,_ = struct.unpack('<II6f',p.payload)
            if v==self.own and not parent and abs(x)<1e4 and abs(z)<1e4 and abs(yaw)<7:
                self.history.push(p.clock,Pose(x*METRES,z*METRES,math.degrees(yaw)%360))
            return
        event = gun_event(p)
        if event is not None:
            vid,what,data = event
            if vid in self.friendly:
                if what=='heading' and vid in self.allies:
                    x,_,z=struct.unpack_from('<3f',p.payload,8)
                    if abs(x)<1e4 and abs(z)<1e4:
                        self.allies[vid][1].push(p.clock,Pose(x*METRES,z*METRES,data))
                return
            actor = self.enemies.get(vid)
            if actor and what=='appear' and vid in self.current:
                actor.visible=True
            if not actor or not actor.visible:
                # Ignore other world objects. Only retain a heading once
                # a turret or ship component for the same ID was observed.
                if what!='heading' or any(r[1]==vid and r[2] in ('sync','appear') for r in self.unbound):
                    self._defer(p.clock,vid,what,data)
                return
            if what == 'heading':
                x,y,z = struct.unpack_from('<3f',p.payload,8)
                if abs(x)<1e4 and abs(z)<1e4:
                    self.positions[vid] = (p.clock,x*METRES,z*METRES)
            self._gun(actor,what,data,p.clock)
            return
        for r in batch(p):
            if isinstance(r,Round):
                self._received(r,now)
            else:
                self._finished(r,now)

    def update(self, packets, now):
        if not math.isfinite(now) or self.at is not None and now<self.at-1e-5:
            raise ValueError('fire clock went backwards')
        self.at = now
        for event in packets:
            if not 0 <= event.clock <= now+.001:
                self.stats['out_of_epoch'] += 1
                continue
            try:
                self._consume(event,now)
            except (ValueError,struct.error,IndexError,OverflowError):
                self.stats['malformed'] += 1
        for key,entry in list(self.rounds.items()):
            until = entry.arc.sea.time_s if entry.arc else entry.shot.server_left/2.75
            if now-entry.shot.clock > until+5:
                self.stats['unconfirmed'] += 1
                self._drop(key,now)

    def view(self, now, *, pose_at=None):
        if not math.isfinite(now) or self.at is None or now<self.at-1e-5:
            raise ValueError('unbound observer view')
        if pose_at is None:
            pose_at = self.history.at(now)
        own = pose_at(0.) if pose_at else None
        batteries = []
        for vehicle,actor in self.enemies.items():
            obs = self.positions.get(vehicle)
            here = obs[1:] if actor.visible and obs and 0<=now-obs[0]<=1.5 else None
            batteries.append(actor.snapshot(now,here,(own.x,own.z) if own else None))
        live = []
        allies=[(c.uid,track.at(now),vol) for c,track,vol in self.allies.values()]
        for entry in self.rounds.values():
            guess = entry.forecast(now,pose_at,self.hull,allies)
            near = guess and guess.get('miss_m',math.inf)<=self.near_m
            if entry.issued is None:
                entry.issued = guess or {}
                self._log('round',**entry.describe(now,with_curve=bool(near)),prediction=guess)
            if not near or guess['eta_s']<0 and not guess.get('if_clear'):
                continue
            arc = entry.arc
            pos = arc.at_time(now-entry.shot.clock)
            live.append(dict(vehicle=entry.shot.owner,id=entry.uid,sid=entry.shot.serial,
                             role=entry.role,position_m=xyz(arc.point(pos)),bearing_deg=round(arc.bearing,3),
                             shot_clock=round(entry.shot.clock,5),raw_pitch_deg=round(math.degrees(entry.shot.pitch),4),
                             ammo=entry.shot.ammo,late=entry.shot.barrel==UNKNOWN_BARREL,
                             **guess))
        live.sort(key=lambda shot:exposure_point(shot)['eta_s'])
        focus = None
        if live:
            primary = min(live, key=lambda r:(not (r['kind']=='hull_envelope' or r.get('possible_exposure')
                                               or r.get('possible_wet_path_m') is not None), r['role']!='main',
                                              r.get('pass_s',math.inf), r['sid']))
            record = self.rounds[primary['vehicle'],primary['sid']]
            focus = record.describe(now,with_curve=True)
            focus['prediction'] = {k:primary[k] for k in ('kind','eta_s','point_m','arrival_deg',
                                    'if_clear','miss_m','pass_height_m','pass_s',
                                    'possible_wet_path_m','possible_exposure') if k in primary}
        return dict(state='observed',clock=round(now,5),near_m=self.near_m,
                    motion_known=bool(own),batteries=batteries,nearby=live,focus=focus,
                    counts=dict(self.stats),confirmed_server_timers=False)
