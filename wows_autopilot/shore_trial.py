"""Training-only low-speed shoreline observations on the bound Tierra del Fuego map."""
import json
import math
from pathlib import Path

from .control_rollout import Controls
from .heading_trial import HeadingTrial
from .island_contact import ContactLatch,hull_frame
from .island_training_binding import bind_island_navigation
from .navigation_map_binding import validate_navigation_map_binding
from .navigation_validation import validate_navigation
from .motion_dynamics import ShipMotionModel
from .shore_escape import ShoreEscape


class ShoreTrial(HeadingTrial):
    def __init__(self,parameters,kinematics,root,plan,folder):
        super().__init__(parameters,kinematics)
        self.model=ShipMotionModel(parameters,kinematics)
        self.root=Path(root);self.folder=Path(folder);self.plan=plan
        self.site=json.loads((self.root/plan['site_file']).read_bytes())['selected']
        self.arena=None;self.map_report=None;self.start_clock=None
        self.recovery_start=None;self.contact_position=None;self.inherited=[]
        self.latch=ContactLatch();self.seen_cruise=False;self.last_state=None
        self.retreat_rudder=None;self.done=False
        self.selector=ShoreEscape();self.resumed=False;self.last_exit=None;self.relapses=0

    def update(self,world,own,frame):
        if frame.get('visible_torpedoes'):
            raise ValueError('unexpected torpedoes in passive shoreline trial')
        state,current=self.observe(world,own)
        self.last_state=state
        if self.arena is None:
            envelope,receipt=bind_island_navigation(self.root,world,frame)
            if receipt['frozen_map_identity']!=self.plan['map_identity']:
                raise ValueError('shore geometry differs from calibrated map')
            self.arena=envelope['public_map'];self.map_report=envelope['report']
            self.start_clock=world.game_clock
            (self.folder/'actual-map.json').write_text(json.dumps(dict(public_map=self.arena,receipt=receipt,report=self.map_report),indent=2))
        validate_navigation_map_binding(self.map_report,world,frame,public_map=self.arena)
        h=hull_frame(world,frame,self.arena);x,n=h['center']['x'],h['center']['n']
        tx,tn=self.site['nominal_xy'];angle=math.radians(state.heading_deg)
        forward=(tx-x)*math.sin(angle)+(tn-n)*math.cos(angle)
        cross=abs((tx-x)*math.cos(angle)-(tn-n)*math.sin(angle))
        elapsed=world.game_clock-self.start_clock
        h.update(elapsed=elapsed,forward_to_site_km=forward,cross_to_site_km=cross,
                 estimated_speed_kn=state.speed_knots,n_points=state.n_points,obstructed=state.obstructed)
        if self.done:return 'stop',Controls(0,0),h
        if self.recovery_start is None:
            if state.n_points==5 and state.speed_knots>5:self.seen_cruise=True
            if elapsed>50 and (cross>.30 or forward<-.05 or elapsed>self.site['max_arrival_s']+25):
                raise ValueError('observed approach left calibrated transect')
            if max(abs(world.speed_knots),abs(state.speed_knots))>10:
                raise ValueError('quarter-ahead approach speed exceeded')
            marker=self.folder/'visual-contact.json'
            disposition=self.latch.inspect(world,frame,world.game_clock,self.start_clock+self.plan['active_seconds'],
                    json.loads(marker.read_bytes()) if marker.exists() else None,motion=state)
            h.update(contact_latch=self.latch.latch,contact_outcome=self.latch.outcome)
            if self.latch.outcome and self.latch.outcome['kind']=='state4_no_contact_confirmed':
                self.results.append(dict(result='state4_without_contact',sequence=world.sequence))
                self.done=True;return 'stop',Controls(0,0),h
            if self.seen_cruise and (state.obstructed or disposition=='recover'):
                if math.hypot(x-tx,n-tn)>.65 or current.rudder!=0:
                    raise ValueError('contact outside reviewed near-shore recovery envelope')
                self.contact_position=(x,n);self.recovery_start=world.game_clock;self.retreat_rudder=current.rudder
                self.inherited=[c for c in self.arena['obstacles'] if min(
                    math.hypot(x+v*math.sin(angle)-c['x'],n+v*math.cos(angle)-c['n'])-c['radiusKm']
                    for v in (-.28205,0,.28205))<.5]
                if not self.inherited:raise ValueError('contact lacks a bound shoreline proxy')
                self.events.append(dict(kind='shore_recovery_started',sequence=world.sequence,
                    game_clock=world.game_clock,observed=h,contact_position=self.contact_position))
            elif disposition=='hold':
                return 'shore_warning_hold',current,h
            elif disposition=='recover':
                raise ValueError('contact reported before established quarter-ahead transit')
            else:
                return 'shore_approach',Controls(1,self.site['rudder'] if elapsed<self.site['hold_s'] else 0),h
        delta=world.game_clock-self.recovery_start
        if delta>120:raise ValueError('reverse clearance not confirmed within 120 seconds')
        tip_min=min(math.hypot(x+v*math.sin(angle)-c['x'],n+v*math.cos(angle)-c['n'])-c['radiusKm']
                    for c in self.inherited for v in (-.28205,0,.28205))
        h.update(retreat_seconds=delta,inherited_clearance_km=tip_min)
        if self.resumed and state.obstructed:
            self.relapses=self.relapses+1 if world.game_clock-self.last_exit<=10 else 0
            self.events.append(dict(kind='escape_relapse' if self.relapses else 'shore_obstructed_again',
                                    sequence=world.sequence,relapse_count=self.relapses))
            if self.relapses>=3:
                self.failure_context=dict(reason='escape_blocked',sequence=world.sequence,relapse_count=self.relapses)
                raise ValueError('escape_blocked after three relapses at the same shore')
            self.resumed=False;self.selector.reset()
        if not self.resumed and not state.obstructed and min(math.hypot(x+v*math.sin(angle)-c['x'],n+v*math.cos(angle)-c['n'])-c['radiusKm']
                        for c in self.inherited for v in (-.28205,.28205))>=0:
            self.resumed=True
            self.last_exit=world.game_clock
            self.events.append(dict(kind='return_to_normal_navigation',sequence=world.sequence,seconds=delta,
                                    speed_kn=state.speed_knots,proxy_clearance_km=tip_min))
        if tip_min>=.5 and math.dist((x,n),self.contact_position)>.28205:
            self.results.append(dict(result='reverse_clearance_observed',sequence=world.sequence,
                                     seconds=delta,inherited_clearance_km=tip_min))
            self.done=True;return 'stop',Controls(0,0),h
        if self.resumed:
            return 'departure_to_clear_water',Controls(-1,self.retreat_rudder),h
        def check(c):
            return validate_navigation(world,frame,state,c,self.parameters,self.arena,[],world.game_clock+world.age_seconds,
                                       dynamics=self.model,confirmed_contact=True)
        desired,audit=self.selector.choose(world.game_clock,current,check)
        h['shore_release']=audit
        if audit['reason']=='escape_blocked':
            self.failure_context=h
            raise ValueError('escape_blocked after reverse and forward candidates')
        if audit['reason']=='waiting_for_reverse_clearance' and desired!=current and not check(desired)['allowed']:
            h['neutral_pulse_withheld']=True
            return 'shore_waiting_for_clearance',current,h
        return 'shore_reverse',desired,h

    def validate_pulse(self,w,frame,desired,key,elapsed_age):
        if frame.get('visible_torpedoes'):
            raise ValueError('unexpected torpedoes in passive shoreline trial')
        proof=validate_navigation(w,frame,self.last_state,desired,self.parameters,self.arena,[],
             w.game_clock+elapsed_age,dynamics=self.model,confirmed_contact=self.recovery_start is not None and not self.resumed)
        if not proof['allowed'] or proof['proposed_key']!=key:
            self.failure_context=dict(sequence=w.sequence,requested_key=key,validation=proof)
            raise ValueError('shore pulse rejected by navigation validation')
        return dict(source_sequence=proof['source_sequence'],proposed_key=key,allowed=True,
                    checked_at=proof['validation_game_clock'],shore_relief=proof.get('shore_relief'))
