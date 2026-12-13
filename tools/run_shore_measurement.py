"""Frozen shoreline experiment. After contact, only the production combat pilot drives."""
from dataclasses import asdict
from datetime import datetime,timezone
import json
import math
from pathlib import Path
import time

from tools.run_director_training import SOURCE
from wows_autopilot.control_feedback import ControlFeedback,navigation_interval
from wows_autopilot.control_rollout import Controls
from wows_autopilot.island_contact import ContactLatch,hull_frame
from wows_autopilot.island_training_binding import VerifiedShoreMap,bind_island_navigation
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.navigation_map_binding import validate_navigation_map_binding
from wows_autopilot.navigation_validation import validate_navigation
from wows_autopilot.shore_combat_pilot import ShoreCombatPilot
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.stop_recovery import StopRecovery
from wows_autopilot.windows_input import BoundedInput,Win32Backend,WindowBinding
from wows_autopilot.world_state import WorldBuilder,component_rows

ROOT=Path(__file__).resolve().parents[1]
def read(p):return json.loads(p.read_bytes())


class ShoreMeasurement:
    def __init__(self,plan,folder,w,f,binding,io,clock=time.monotonic):
        self.plan=plan;self.folder=folder;self.io=io;self.clock=clock
        self.start=w.game_clock;self.hp=f['own_ship']['health']['health'];self.context=(w.source_session,w.battle_serial)
        self.site=read(ROOT/plan['site_file'])['selected']
        own=next(s for s in w.ships if s.own)
        spawn=plan['spawn'];p=(own.map_xy[0]*w.map_width_km,(1-own.map_xy[1])*w.map_height_km)
        error=math.dist(p,(spawn['x'],spawn['north']))
        if (error>spawn['radius_km'] or abs((own.heading_degrees-spawn['heading']+180)%360-180)>spawn['heading_tolerance_deg']
                or abs(w.speed_knots)>.1 or w.telegraph or w.rudder_command):
            raise ValueError(f'initial spawn or controls mismatch: {p}, heading {own.heading_degrees}')
        self.shore_map=None
        if plan.get('room',{}).get('mapName'):
            self.shore_map=VerifiedShoreMap(ROOT,plan,w,f)
            self.map,self.map_report,receipt=self.shore_map.public_map,self.shore_map.report,self.shore_map.initial_receipt
        else:
            env,receipt=bind_island_navigation(ROOT,w,f);self.map=env['public_map'];self.map_report=env['report']
            if receipt['frozen_map_identity']!=plan['map_identity']:raise ValueError('map geometry mismatch')
        (folder/'actual-map.json').write_text(json.dumps(dict(public_map=self.map,receipt=receipt,report=self.map_report),indent=2))
        self.model,bundle=load_shared_motion(ROOT)
        self.pilot=ShoreCombatPilot(ROOT,plan,w,self.map,self.map_report,self.model,bundle,binding,io,
                                    clock=clock,shore_map=self.shore_map)
        self.feedback=ControlFeedback(replan_missed_input=True);self.last_pulse=-math.inf
        self.approach_inputs=[];self.latch=ContactLatch();self.contact=None;self.seen_cruise=False
        self.last_distance=None;self.away_since=None;self.departure=None;self.handoff=None;self.formal_seen=False
        self.last_formal=None;self.stop=None;self.terminal=None;self.failure=None

    def approach(self,w,f,state,current,desired):
        now=self.clock();key=self.feedback.preview_key(current,desired,w.sequence,now)
        if key is None or now-self.last_pulse<navigation_interval(key):return None
        if key not in ('w','q','e') or desired.telegraph!=1:raise ValueError('invalid approach command')
        if len(self.approach_inputs)>=self.plan['approach_inputs']:raise ValueError('approach input budget')
        self.io.check()
        game=w.game_clock+w.age_seconds
        proof=validate_navigation(w,f,state,desired,self.model.parameters,self.map,[],game,dynamics=self.model)
        if not proof['allowed'] or proof['proposed_key']!=key:raise ValueError('approach pulse rejected')
        if w.age_seconds+self.clock()-now>.75:return None
        self.io.key_pulse(key);self.last_pulse=self.clock()
        self.feedback.submitted(key,current,desired,w.sequence,self.last_pulse)
        record=dict(sequence=w.sequence,clock=w.game_clock,key=key,owner='approach')
        self.approach_inputs.append(record)
        return record

    def step(self,w,f,utc):
        if (w.source_session,w.battle_serial)!=self.context:raise ValueError('shore battle binding changed')
        validate_navigation_map_binding(self.map_report,w,f,public_map=self.map)
        state=self.pilot.observe(w);current=Controls(w.telegraph,w.rudder_command)
        self.feedback.acknowledge(current,w.sequence,self.clock(),w.jammed_axes)
        h=hull_frame(w,f,self.map);x,n=h['center']['x'],h['center']['n']
        tx,tn=self.site['nominal_xy'];a=math.radians(state.heading_deg);elapsed=w.game_clock-self.start
        forward=(tx-x)*math.sin(a)+(tn-n)*math.cos(a);cross=abs((tx-x)*math.cos(a)-(tn-n)*math.sin(a))
        row=dict(kind='sample',sequence=w.sequence,game_clock=w.game_clock,elapsed=elapsed,speed_knots=w.speed_knots,
                 estimated_speed_knots=state.speed_knots,speed_source=state.speed_source,n_points=state.n_points,
                 obstructed=state.obstructed,telegraph=current.telegraph,rudder_command=current.rudder,heading_control=h)
        if (elapsed>=self.plan['active_seconds'] or f.get('visible_torpedoes') or f['own_ship']['health']['health']<self.hp
            or any(not s.own and s.alive and s.distance_km is not None and s.distance_km<3 for s in w.ships)):
            raise ValueError('experiment deadline, damage or unexpected close contact')
        if self.contact is None:
            if max(abs(state.speed_knots),abs(w.speed_knots))>9:raise ValueError('approach exceeds nine knots')
            if elapsed>50 and (cross>.30 or forward<-.05 or elapsed>self.site['max_arrival_s']+25):
                raise ValueError('observed transect outside preflight')
            self.seen_cruise|=bool(state.n_points==5 and state.speed_knots>5)
            marker=self.folder/'visual-contact.json'
            mode=self.latch.inspect(w,f,self.clock(),self.clock()+self.plan['active_seconds']-elapsed,
                                   read(marker) if marker.exists() else None,motion=state)
            h.update(contact_latch=self.latch.latch,contact_outcome=self.latch.outcome)
            if self.latch.outcome and self.latch.outcome['kind']=='state4_no_contact_confirmed':
                self.terminal='state4_without_contact';return dict(row,phase='stop')
            if mode=='recover' or state.obstructed:
                if not self.seen_cruise or math.hypot(x-tx,n-tn)>.65 or current.rudder!=0:
                    raise ValueError('contact outside verified approach')
                if self.feedback.pending_command():raise ValueError('approach command still in flight at handoff')
                self.contact=dict(sequence=w.sequence,game_clock=w.game_clock,x=x,n=n,approach_heading=state.heading_deg,obstructed=state.obstructed,
                                  evidence=self.latch.outcome,observed=h)
            else:
                # Past the staging point the existing quarter-ahead/centered helm is latched.
                # No new host pulse is permitted in the final 0.65 km.
                if mode=='active' and forward>.65:
                    desired=Controls(1,self.site['rudder'] if elapsed<self.site['hold_s'] else 0)
                    row['approach_input']=self.approach(w,f,state,current,desired)
                elif mode=='active' and current!=Controls(1,0):raise ValueError('unexpected helm at staging point')
                if 60<elapsed<62:self.pilot.step(w,f,utc,warmup=True)
                return dict(row,phase='approach' if mode=='active' else 'warning_hold')
        # At and after contact there is no path back to approach().
        delta=w.game_clock-self.contact['game_clock']
        approach=math.radians(self.contact['approach_heading'])
        distance=(self.contact['x']-x)*math.sin(approach)+(self.contact['n']-n)*math.cos(approach)
        if state.n_points==5 and abs(state.speed_knots)>1 and distance>0 and self.last_distance is not None and distance>self.last_distance:
            if self.away_since is None:self.away_since=w.game_clock
            if self.departure is None and w.game_clock-self.away_since>=2:
                self.departure=dict(sequence=w.sequence,onset_clock=self.away_since,confirmed_clock=w.game_clock,
                                    distance_km=distance,source='five-point |speed| >1 kn and displacement along outward approach axis increasing continuously for 2 s')
        else:self.away_since=None
        self.last_distance=distance
        if delta>=120 and self.departure is None:raise ValueError('no measured shore departure within 120 seconds')
        note=self.pilot.step(w,f,utc,confirmed_contact=(bool(self.contact['evidence']) and w.sequence==self.contact['sequence']))
        self.last_formal=note;row.update(phase='production_navigation',formal=note)
        guard=note['navigation_guard'];reason=guard.get('reason')
        if note['state']=='terminal_alert':
            self.failure='escape_blocked or two relapses';self.terminal='formal_stop'
        elif note['state']=='handoff_observed' and not self.formal_seen:
            self.failure='formal pilot did not enter shore release on contact';self.terminal='formal_stop'
        elif reason=='reverse_before_steering_out_of_inherited_shore_proxy':
            self.formal_seen=True
        elif self.formal_seen and note['state']!='observation_expired' and self.handoff is None:
            self.handoff=dict(sequence=w.sequence,clock=w.game_clock,elapsed_since_contact_s=delta,observed=h)
        if self.departure and self.handoff:self.terminal='observed_departure_and_handoff'
        return row

    def stop_step(self,w,f):
        mono=self.clock();game=w.game_clock+w.age_seconds
        if self.stop is None:
            pending=(self.pilot.loop.feedback if self.pilot.started else self.feedback).pending_command()
            self.stop=StopRecovery.from_observation(w,f,authorized=True,now_game=game,now_monotonic=mono,
                pending_command=pending,clock=self.clock,stop_requested=self.io.cancel.is_set,
                duration_seconds=120,max_key_inputs=12,island_training_scenario=self.plan['scenario'],shore_map=self.shore_map,
                confirmed_grounding=self.contact is not None)
        return self.stop.step(w,f,self.io,now_game=game,now_monotonic=mono)


def check_frame(plan,frame):
    limits=dict(frame.get('probe_sampling',{}).get('capture_limits') or {})
    limits.setdefault('start_when','battle_active')
    info=component_rows(frame,'battleInfo')
    roster=frame.get('roster_parameters') or []
    expected_map=plan.get('room',{}).get('mapName','IDS_SPACES/22_TIERRA_DEL_FUEGO')
    if (limits!=plan['capture_limits'] or not frame.get('battle_started') or len(info)!=1
            or info[0].get('scenario')!=plan['scenario'] or info[0].get('battleType')!='TrainingBattle'
            or not isinstance(expected_map,str) or not expected_map.startswith('IDS_SPACES/') or len(expected_map)<=11
            or info[0].get('mapName')!=expected_map or info[0].get('isReplayPlaying') is not False
            or str(frame.get('game_version','')).split(',')[-1].strip()!=plan['build']):
        raise ValueError('shore capture limits, map, mode or build mismatch')
    own=frame['own_ship']
    if (len(roster)!=2 or {r.get('ui_id') for r in roster}=={own['uiId']}
            or len({r.get('team_id') for r in roster})!=2 or any(r.get('team_id') is None for r in roster)
            or not any(r.get('ui_id')==own['uiId'] for r in roster)
            or {r['binding']['parameter_id'] for r in roster}!={4074714928,4276041424}):
        raise ValueError('shore roster differs from Schlieffen and Yamato')


def run(plan,folder):
    binding=WindowBinding(**read(ROOT/'evidence/live-window.json'))
    io=BoundedInput(Win32Backend(binding,stop_on_escape=True))
    builder=WorldBuilder(static_maps=load_default_static_maps())
    trial=None;previous=None;last_fresh=time.monotonic();failure=None;stopped=False
    deadline=last_fresh+plan['waiting_seconds']
    try:
        with (folder/'shore_contact.jsonl').open('x',encoding='utf8') as log:
            def emit(row):
                log.write(json.dumps(row,allow_nan=False)+'\n');log.flush()
            while time.monotonic()<deadline:
                io.check()
                if (SOURCE/'pause.json').exists():raise ValueError('probe paused during shore capture')
                try:f=read(SOURCE/'snapshot.json')
                except (OSError,ValueError):f={}
                cid=(f.get('probe_sampling',{}).get('capture_limits') or {}).get('id')
                if cid!=plan['capture_id'] or not f.get('battle_started') or f.get('sequence')==previous:
                    if trial and time.monotonic()-last_fresh>3:raise ValueError('fresh shore samples stopped')
                    time.sleep(.03);continue
                if trial is None and f['probe_sampling']['capture_elapsed_wall_seconds']<2.5:
                    time.sleep(.03);continue
                check_frame(plan,f)
                utc=datetime.now(timezone.utc);w=builder.build(f,utc)
                if w.age_seconds>.75:
                    if trial and time.monotonic()-last_fresh>3:raise ValueError('shore samples stale')
                    time.sleep(.03);continue
                previous=w.sequence;last_fresh=time.monotonic()
                if trial is None:
                    emit(dict(kind='spawn',sequence=w.sequence,pose=[dict(map_xy=s.map_xy,heading=s.heading_degrees)
                              for s in w.ships if s.own]))
                    trial=ShoreMeasurement(plan,folder,w,f,binding,io)
                    deadline=last_fresh+plan['active_seconds']+125
                    continue
                if trial.terminal is None:
                    try:
                        row=trial.step(w,f,utc);emit(row)
                    except Exception as exc:
                        failure=repr(exc);trial.terminal='stop_after_error'
                        emit(dict(kind='trial_error',sequence=w.sequence,reason=failure))
                if trial.terminal:
                    status=trial.stop_step(w,f)
                    emit(dict(kind='stop_recovery',sequence=w.sequence,game_clock=w.game_clock,
                              observed_speed_kn=w.speed_knots,state=status['state'],stopped_verified=status['stopped_observed']))
                    if status['stopped_observed']:stopped=True;break
                    if status['state']=='grounded_drift':
                        trial.terminal='grounded_drift';failure=status['failure'];break
            else:raise TimeoutError('shore experiment deadline')
    except Exception as exc:
        failure='; '.join(filter(None,[failure,repr(exc)]))
    finally:
        io.release_all()
        if trial:trial.pilot.close()
        summary=dict(capture_id=plan['capture_id'],failure=failure or (trial.failure if trial else None),
            stopped_verified=stopped,terminal=trial.terminal if trial else None,
            approach_inputs=trial.approach_inputs if trial else [],formal_inputs=trial.pilot.gate.input_events if trial else [],
            contact=trial.contact if trial else None,departure=trial.departure if trial else None,
            handoff=trial.handoff if trial else None,last_formal=trial.last_formal if trial else None,
            stop_recovery=trial.stop.status() if trial and trial.stop else None)
        (folder/'shore_contact-summary.json').write_text(json.dumps(summary,indent=2))
    if summary['failure'] or not stopped:raise RuntimeError(str(summary['failure'] or 'stop unverified'))
