"""Foreground-only view, rack acknowledgements and one-click dispatch."""
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from math import degrees, radians, sin
from statistics import median

from .control_rollout import Controls
from .knife_damage import estimate as estimate_damage
from .knife_fire import MAX_DISTANCE, plan_release
from .knife_geometry import XY, centre, difference, unit
from .knife_navigation import moving_contacts
from .knife_observation import ContactHistory, _point, full_racks, read_racks, visible_contacts
from .knife_policy import live_pass, aiming_bank
from .knife_pass import remaining_bank
from .knife_tracker import Frame, HullTracker
from .training_torpedo_cycle import mode_target
from .weapon_ui import observed_weapon_mode
from .world_state import component_rows, number, own_navigation_position

FAST_TTL=.105


@dataclass(frozen=True)
class Sight:
    time: float
    slot: int
    camera: float
    ship: object
    command: Controls
    racks: tuple
    tracks: tuple
    locked: frozenset
    forecast: object


def fast_read(packet, world, frame, model, state, kit, capture, now, tracker, contacts, wall):
    """Corroborate the short packet with the current bound observation.

    Unknown identities, bad map units, gaps and hidden contacts cannot inherit
    a lock from the previous frame. A cached frame never authorizes a click.
    """
    if (not packet or packet.get('gameplay_inputs') is not False or
            packet.get('capture_id')!=capture or packet.get('session')!=world.source_session or
            packet.get('battle_serial')!=world.battle_serial or packet.get('source_frame')!=world.sequence or
            not number(packet.get('game_clock')) or packet['game_clock']<world.game_clock or
            not -.015<=now-packet['game_clock']<=FAST_TTL or not packet.get('knife')):
        return None
    stamp=datetime.fromisoformat(packet['utc'].replace('Z','+00:00'))
    if stamp.tzinfo is None:
        stamp=stamp.replace(tzinfo=timezone.utc)
    if not -.015<=(wall-stamp).total_seconds()<=FAST_TTL:
        return None
    q=packet['knife']
    uid=world.own_id
    own=next(s for s in world.ships if s.own)
    cam=q['camera']
    owner=frame['own_ship']
    if (q['owner']!=uid or own.entity_id!=uid or owner.get('uiId')!=uid or
            q['parameter']!=kit.parameter or own.parameter_id!=kit.parameter or
            (owner.get('status') or {}).get('vehicle_id')!=cam.get('observedShipId') or
            type(cam.get('observedShipId')) is not int or not number(cam.get('yaw')) or
            any(cam.get(k) is not False for k in ('observing','isBinocular','isTactical','isAnimating')) or
            q['slot'] not in (0,2) or type(q['slot']) is not int or
            not number(world.native_unit_km) or abs(world.native_unit_km-.03)>.0001):
        return None
    t=packet['game_clock']
    raw=_point(q['position'])
    hx,hy,az=q['home']
    if not all(number(x) for x in (hx,hy,az)) or not own.native_xz:
        return None
    head,racks=read_racks(kit,uid,raw,degrees(az),q['ammo'],q['modules'],q['guns'])
    width,height=world.map_width_km,world.map_height_km
    base=XY(*own_navigation_position(world,own,width,height)[:2])
    pos=base+raw-XY(*own.native_xz)*.03
    if (pos-base).norm()>.23*(t-world.game_clock)+.035:
        return None
    if (pos-XY(hx*width,(1-hy)*height)).norm()>.18:
        return None
    axes={a['type']:a for a in q['controls']}
    if len(axes)!=len(q['controls']) or not all(number(axes[n]['value']) for n in (0,1)):
        return None
    control=Controls(axes[0]['state'],axes[1]['state'])
    rudder=axes[1]['value']/radians(model.parameters.max_rudder_angle_deg)
    if abs(rudder)>1.001:
        return None
    # Estimate using only past positions. Feed the synchronized actuator to
    # the trajectory, not to current readiness checks.
    estimate=tracker.push(Frame(t,pos,head,control,max(-1.,min(1.,rudder))),model)
    current=replace(state,x=pos.x,north=pos.north,heading_deg=head,rudder_fraction=rudder)
    if estimate:
        current=replace(current,speed_knots=estimate.initial.speed_knots,
                        yaw_rate_deg_s=estimate.initial.yaw_rate_deg_s,
                        course_slip_deg=estimate.initial.course_slip_deg)
    seen={s.id:s for s in visible_contacts(world,own)}
    fresh=[]
    rejected=[]
    locked=set()
    for item in q['targets']:
        target=seen.get(item['id'])
        if not target or not all(number(item[k]) for k in ('x','y','heading','distance')):
            continue
        mark=XY(item['x']*width,(1-item['y'])*height)
        if not 0<item['distance']<=5.4:
            continue
        if ((mark-target.pos).norm()>.22*(t-world.game_clock)+.09 or
                abs((mark-pos).norm()-item['distance'])>.16):
            rejected.append((target.id,target.parameter))
            continue
        fresh.append(replace(target,pos=mark,heading=degrees(item['heading'])%360,
                             tracked=False,velocity=XY(0.,0.)))
        if type(item.get('flags')) is int and item['flags'] & 4:
            locked.add(target.id)
    if len({v.id for v in fresh})!=len(fresh) or len(locked)>1:
        return None
    return Sight(t,q['slot'],degrees(cam['yaw'])%360,current,control,racks,
                 contacts.update(t,fresh,rejected_fixes=rejected),frozenset(locked),estimate)


class KnifeView:
    def __init__(self, director, counts_per_radian):
        self.director=director
        self.scale=radians(1.)*counts_per_radian
        self.last_input=-1.
        self.last_slot=-1.
        self.last_lock=-1.
        self.last_shift=-1.
        self.tick=-1
        self.last_event=None
        self.discard()

    def discard(self):
        self.sight=None
        self.contacts=ContactHistory()
        self.tracker=HullTracker()
        self.clear_motion()

    def clear_motion(self):
        """Retire a camera stroke without losing live rack and contact samples."""
        self.last_error=None
        self.last_yaw=None
        self.view_steps=[]
        self.convergence=None

    def _convergence(self,obs,side):
        """Fit parallax for camera guidance only. It never replaces measured bores."""
        lengths=[]
        for rack in obs.racks:
            if not rack.ready or rack.side!=side or not rack.aligned:
                continue
            delta=difference(obs.camera,rack.yaw)
            if not .25<abs(delta)<5.:
                continue
            across=rack.offset.rotated(obs.ship.heading_deg).dot(unit(rack.yaw+90.))
            depth=across/sin(radians(delta))
            if .25<depth<6.:
                lengths.append(depth)
        previous=self.convergence
        depth=(previous[2] if previous and previous[0]==side and
               0.<=obs.time-previous[1]<.8 else None)
        if lengths:
            current=median(lengths)
            depth=current if depth is None else depth+.3*(current-depth)
            self.convergence=side,obs.time,depth
        return depth

    def report(self, runtime, state, **fields):
        ident=state, fields.get('target'), fields.get('side')
        if self.last_event!=ident:
            runtime.events.append(dict(kind='knife_view',state=state,source_frame=runtime.world.sequence,**fields))
            self.last_event=ident

    def observe(self, runtime, packet, new_frame, now_utc):
        world,frame=runtime.world,runtime.frame
        if new_frame:
            self.sight=None
            own=next(s for s in world.ships if s.own)
            try:
                _,racks=full_racks(frame,self.director.kit,own)
                self.director.salvos.observe(world.game_clock,racks)
            except (TypeError,KeyError,ValueError) as e:
                self.report(runtime,'missing_rack_state',detail=str(e)[:120])
        if not isinstance(packet,dict) or packet.get('capture_id')!=runtime.capture_id:
            return False
        tick=packet.get('projection_tick')
        if type(tick) is not int or tick<=self.tick or packet.get('source_frame')!=world.sequence:
            return False
        self.tick=tick
        try:
            model=self.director.fleet_models.for_world(world)[0]
            self.sight=fast_read(packet,world,frame,model,runtime._motion_sample.state,
                                 self.director.kit,runtime.capture_id,runtime.training_gate.times()['now_game'],
                                 self.tracker,self.contacts,now_utc or datetime.now(timezone.utc))
        except (AttributeError,KeyError,IndexError,StopIteration,ValueError,TypeError) as e:
            self.sight=None
            self.report(runtime,'invalid_fast_read',detail=str(e)[:120])
        if self.sight is None:
            if packet.get('knife_error'):
                self.report(runtime,'fast_observation_failed',detail=str(packet['knife_error'])[:120])
            return False
        self.director.salvos.observe(self.sight.time,self.sight.racks)
        return True

    def _move(self,io,now,desired,current,*,max_step=74):
        if desired is None or now-self.last_input<.015:
            return
        delta=difference(desired,current)
        # Resolve the 180-degree tie consistently; send bounded wide-view counts.
        if abs(delta)>174 and self.last_error is not None and delta*self.last_error<0:
            delta=-delta
        self.last_error=delta
        if abs(delta)<.07:
            return
        dx=round(max(-max_step,min(max_step,delta*self.scale*.58)))
        if dx:
            io.aim_step(dx,0)
            self.last_input=now
            return dx/self.scale

    def _remaining(self,obs,previous):
        """Account for view pulses not yet visible in a newer camera sample.

        Only the servo uses this estimate. The launch solution always sees
        the actual yaw. Natural camera movement can retire our estimate
        early; an unobserved movement must not persist across a sight gap.
        """
        moved=difference(obs.camera,previous)
        remaining=[]
        for t,step in self.view_steps:
            if obs.time-t>=FAST_TTL:
                continue
            if moved*step>0.:
                consumed=step if abs(moved)>=abs(step) else moved
                moved-=consumed
                step-=consumed
            if abs(step)*self.scale>.5:
                remaining.append((t,step))
        self.view_steps=remaining
        return sum(v for _,v in remaining)

    def _train(self,io,now,obs,target,side,solution):
        """Follow the intercept itself at full angular speed.

        Apply continuity only to the residual fan correction. Differentiating
        the winning interval would amplify switches between adjacent lanes,
        particularly as a launcher loses and regains its ready marker.
        """
        identity=(target.id,target.parameter,side,obs.slot,target.id in obs.locked)
        previous=self.last_yaw
        dt=obs.time-previous[1] if previous and previous[0]==identity else 0.
        ref=solution.reference
        desired=solution.yaw
        offset=0.
        limit=74
        if ref is not None:
            offset=difference(desired,ref)
            if .008<dt<.15 and previous[3] is not None:
                # Reject a one-tick jump in the preferred lane. Do not
                # filter target motion, wrap through 0, or carry this term
                # across a lock handoff or a gap in the sight.
                offset=previous[2]+(offset-previous[2])*dt/(.055+dt)
            cadence=dt if .008<dt<.15 else .025
            lead=min(.10,cadence/.58)*solution.rate if abs(solution.rate)<45. else 0.
            desired=ref+offset+lead
            if solution.reason=='track_inbound':
                # Pre-train across the hull-to-lead gap at a rate the
                # physical tubes can follow. A new contact or the live
                # firing interval still has the full wide-camera authority.
                rates=[r.dps for r in obs.racks if r.side==side and r.ready]
                if rates:
                    limit=min(74,max(1,round(self.scale*cadence*(min(rates)+abs(solution.rate)))))
        if .008<dt<FAST_TTL and previous[3] is not None and ref is not None:
            pending=self._remaining(obs,previous[4])
            if pending and abs(solution.rate)<45.:
                desired+=solution.rate*(obs.time-self.view_steps[0][0])
        else:
            self.view_steps=[]
            pending=0.
        self.last_yaw=identity,obs.time,offset,ref,obs.camera
        step=self._move(io,now,desired,obs.camera+pending,max_step=limit)
        if step and ref is not None:
            self.view_steps.append((obs.time,step))

    def tick_view(self,runtime,io,fresh,new_frame):
        gate=runtime.training_gate
        decision=runtime.decision
        if (not decision or not gate.current(decision) or runtime._operator_helm_only
                or runtime.input_handoff or not runtime._current_sample('knife_camera')):
            return
        d=self.director
        strategy=decision['foundation']['proposal']['strategy']
        encounter=strategy.get('closeEncounter')
        body=strategy.get('knife') or encounter
        if not body or 'generation' not in body:return
        selected=decision.get('focus_id')
        inventory=d.salvos.snapshot()
        if (inventory.generation!=body['generation'] or inventory.ram or body['phase']!='pass'
                or not selected or not runtime._torpedo_clicks_left() or d.water is None):
            return
        now=gate.times()['now_game']
        side=body['side']
        # A helm correction to avoid a contact is already part of this order.
        # Keep the view tracking on the measured trajectory. A superseding
        # safety decision or any failed water/ally check still prevents release.
        can_launch=body['guard'] in ('advance','avoid_observed_hazard')
        train_only=body['guard'] in ('preserve_helm_release','back_clear_of_shore',
                                     'brake_for_shore','clear_of_shore')
        if not (can_launch or train_only) or decision['navigation'].get('foundation_safety_override'):
            return
        cameras=component_rows(runtime.frame,'camera')
        if len(cameras)!=1:
            return
        if new_frame and cameras[0].get('isBinocular') is True:
            if cameras[0].get('isAnimating') is False and now-self.last_shift>.75:
                io.key_pulse('shift')
                self.last_shift=now
            return
        if not fresh:
            return
        obs=self.sight
        if not obs or not -.015<=now-obs.time<=FAST_TTL:
            return
        physical=obs
        if encounter:
            obs=replace(obs,racks=aiming_bank(obs.racks,side))
        if not any(r.side==side and r.ready and r.key in inventory.ready for r in obs.racks):
            self.report(runtime,'side_unavailable',target=selected,side=side,tick=self.tick)
            return
        world=runtime.world
        own=next(s for s in world.ships if s.own)
        target=next((t for t in obs.tracks if t.id==selected),None)
        if target is None:
            # Following-bank handoff. The previous hull can still be in
            # the 5 km packet while the new visible focus is just outside.
            # Use the full observation only to turn the wide camera.
            if (not encounter and not inventory.pending and obs.slot==2 and observed_weapon_mode(runtime.frame)==2
                    and any(r.side==-side and r.key in inventory.spent for r in obs.racks)
                    and gate.accepted_focus==selected and gate.lease.side==side
                    and d.field_binding.source=='field' and 0.<=obs.time-world.game_clock<=.75):
                far=next((t for t in visible_contacts(world,own) if t.id==selected),None)
                if far and (far.pos-centre(obs.ship)).norm()>=5.:
                    self.report(runtime,'train_next_side',target=selected,side=side,tick=self.tick)
                    self._move(io,now,(far.pos-centre(obs.ship)).bearing(),obs.camera)
            return
        if encounter and ((target.pos-centre(obs.ship)).norm()>4. or target.parameter!=body.get('parameter')):
            return
        pursuit=(body.get('closingPass') is True or
                 inventory.discharged_once and body.get('reason')=='rearmed_during_pursuit')
        reference=body.get('encounterHeading')
        angular=body.get('angularOpportunity') is True
        if not angular and not live_pass(obs.ship,target,reference,pursuit):
            self.report(runtime,'outside_current_approach',target=selected,side=side,tick=self.tick)
            return
        if inventory.covered(target,obs.time):
            self.report(runtime,'confirmed_spread_in_flight',target=selected,side=side,tick=self.tick)
            return
        friends=[]
        for ship in world.ships:
            if ship.alive and not ship.own and ship.team_id==own.team_id and ship.map_xy is None:
                return
        for _,pos,velocity,radius,ally in moving_contacts(world,own):
            if ally:
                friends.append((pos+velocity*(obs.time-world.game_clock),velocity,radius))
        if d.field_binding.source!='field':
            return
        model=d.fleet_models.for_world(world)[0]
        solution=plan_release(d.kit,obs.ship,model,obs.command,target,side,
                              obs.racks,obs.camera,d.water,friends,lock=selected in obs.locked,
                              selected=obs.slot==2,available=inventory.ready,forecast=obs.forecast,pursuit=pursuit,
                              encounter_heading=reference,convergence=self._convergence(obs,side),
                              angular=angular,full_pattern=(body.get('fullPattern') is True and
                                  (bool(encounter) or remaining_bank(inventory,obs.racks)==side)))
        status=solution.reason
        if solution.fire:
            if not can_launch:
                status='preparing_during_shore_maneuver'
            elif inventory.pending:
                status='waiting_reload_receipt'
            elif obs.forecast is None:
                status='measuring_own_motion'
            elif observed_weapon_mode(runtime.frame)!=2 or not mode_target(runtime.frame,str(selected)):
                status='waiting_for_full_hud'
            else:
                status='intercept_ready'
        self.report(runtime,status,target=target.id,side=side,
                    estimated_lanes=solution.coverage,guarded_lanes=solution.guarded,range_km=solution.distance,
                    finishing_damage=round(solution.sufficient),camera_deg=round(obs.camera,3),
                    desired_deg=round(solution.yaw%360.,3) if solution.yaw is not None else None,
                    tick=self.tick,phase=body['phase'])
        def current(stamp):
            return (self.sight is physical and -.015<=stamp-obs.time<=FAST_TTL
                    and gate.current(decision) and not d.salvos.snapshot().ram
                    and gate.accepted_focus==target.id and gate.lease.side==side
                    and d.field_binding.source=='field')
        if solution.reason=='select_torpedoes':
            if (observed_weapon_mode(runtime.frame)==0 and now-self.last_slot>1.15
                    and current(gate.times()['now_game'])):
                io.knife_select(target.id,check=current)
                self.last_slot=now
            return
        if solution.reason=='acquire_lock' and abs(difference(solution.yaw,obs.camera))<1.:
            # A surviving target may retain the lock on the previous side.
            # Transfer it only once our chosen hull is centred and distinct.
            overlap=any((q.pos-centre(obs.ship)).norm()<.01 or
                        abs(difference((q.pos-centre(obs.ship)).bearing(),obs.camera))<1.
                        for q in obs.tracks if q.id!=selected)
            if (not overlap and selected not in obs.locked and
                    not mode_target(runtime.frame,str(selected)) and now-self.last_lock>.65
                    and current(gate.times()['now_game'])):
                io.key_pulse('x')
                self.last_lock=now
            return
        if status=='intercept_ready':
            if not current(gate.times()['now_game']):
                return
            def check(frame,proposal,stamp,bound_world):
                if (not current(stamp) or frame is not runtime.frame or bound_world is not world
                        or body['guard'] not in ('advance','avoid_observed_hazard')
                        or decision['navigation'].get('foundation_safety_override')
                        or obs.slot!=2 or obs.locked!=frozenset((target.id,))):
                    return 'knife source, side or lock changed'
                latest=d.salvos.snapshot()
                if latest.pending or not set(solution.keys)<=latest.ready:
                    return 'knife reload state changed'
                if not encounter and solution.distance>MAX_DISTANCE and remaining_bank(latest,obs.racks)!=side:
                    return 'remaining bank changed before extended shot'
                return None
            # Neither rack order nor a future hit can be assumed at click
            # time. Bind the estimate to the one real reload receipt.
            from .knife_fire import PIVOT
            pose=obs.forecast.course(PIVOT).at(PIVOT)
            estimates={r.key:estimate_damage(d.kit,r,pose,target,r.yaw,obs.time)
                       for r in obs.racks if r.key in solution.keys}
            io.training_torpedo_click(str(target.id),solution.keys,check=check)
            d.salvos.submitted(obs.time,solution.keys,selected,estimates=estimates)
            return
        if solution.yaw is not None and current(gate.times()['now_game']):
            self._train(io,now,obs,target,side,solution)
