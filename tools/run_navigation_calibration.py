"""Bounded Ocean propulsion/rudder experiment using fresh own-ship observations.

No tactical target selection, camera aiming, or weapon firing. The program is
for identification; later held-out heading/path trials assess control quality.
"""
import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import json
import hashlib
import math
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.control_feedback import ControlFeedback
from wows_autopilot.control_rollout import Controls
from wows_autopilot.control_rollout import MotionParameters
from wows_autopilot.heading_trial import HeadingTrial
from wows_autopilot.route_trial import RouteTrial
from wows_autopilot.turn_calibration import TurnCalibration,A2_SCHEDULE
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.world_state import WorldBuilder,component_rows
from wows_autopilot.secondary_state import decode_secondary_state
from wows_autopilot.navigation_receipts import after_key
from wows_autopilot.actuator_profile import motion_parameters
from wows_autopilot.control_envelope import StoppingErrorEnvelope,TrajectoryErrorEnvelope
from wows_autopilot.windows_input import BoundedInput,Win32Backend,WindowBinding

SOURCE=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe')
PROGRAM=[('quarter_straight',40,1,0),('quarter_half_rudder',25,1,1),('quarter_center',15,1,0),
         ('half_straight',40,2,0),('half_full_rudder',30,2,2),('half_center',25,2,0),
         ('full_straight',45,4,0),('full_opposite_rudder',30,4,-2),('full_center',25,4,0),
         ('full_half_rudder',25,4,1),('full_center_again',15,4,0),('decelerate_half',30,2,0)]
HOLDOUT_PROGRAM=[('threequarter_straight',45,3,0),('threequarter_full_rudder',20,3,2),
    ('threequarter_center',25,3,0),('threequarter_opposite_half',20,3,-1),('threequarter_center_again',20,3,0),
    ('stop_before_reverse',55,0,0),('reverse_straight',40,-1,0),('reverse_half_rudder',25,-1,1),
    ('reverse_center',20,-1,0),('reverse_opposite_full',20,-1,-2),('reverse_center_again',20,-1,0)]
PROGRAMS={'response_v1':PROGRAM,'holdout_v1':HOLDOUT_PROGRAM,'heading_capture_v1':[],'heading_quick_v1':[],'heading_retarget_v1':[],'heading_envelope_v1':[],'route_training_v1':[],'turn_calibration':[]}
PROGRAMS['turn_history_calibration']=[]


def phase_at(elapsed,turn_sign=1,program=PROGRAM):
    start=0.
    for name,duration,gear,rudder in program:
        if elapsed<start+duration:return name,Controls(gear,rudder*turn_sign)
        start+=duration
    return 'stop',Controls(0,0)


def main(argv=None,*,frozen_plan=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute',action='store_true')
    parser.add_argument('--capture',required=True)
    parser.add_argument('--run-name',default='propulsion-rudder-v1')
    parser.add_argument('--program',choices=tuple(PROGRAMS),default='response_v1')
    parser.add_argument('--kinematic-candidate',type=Path)
    parser.add_argument('--wait-seconds',type=int,default=300)
    parser.add_argument('--route-catalog',type=Path)
    parser.add_argument('--route-name',default='east_hook')
    parser.add_argument('--route-distance-km',type=float,default=10.)
    parser.add_argument('--route-gear',type=int,default=2)
    parser.add_argument('--smooth-route',action='store_true')
    parser.add_argument('--narrow-proxy',action='store_true')
    parser.add_argument('--transit-gear',type=int)
    parser.add_argument('--trajectory-envelope',type=Path)
    args=parser.parse_args(argv)
    runner_digest=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    program=PROGRAMS[args.program];duration={'heading_capture_v1':540,'heading_quick_v1':240,'heading_retarget_v1':400,'heading_envelope_v1':600,'route_training_v1':600}.get(args.program,sum(p[1] for p in program))
    heading_trial=None;input_budget=600 if args.program=='route_training_v1' else 220
    expected_map='IDS_SPACES/00_CO_OCEAN'
    if args.program in ('turn_calibration','turn_history_calibration'):duration=600
    if args.program.startswith('heading_') or args.program in ('route_training_v1','turn_calibration' ,'turn_history_calibration'):
        if args.kinematic_candidate is None:raise ValueError('explicit experimental angular model required')
        candidate=json.loads(args.kinematic_candidate.read_text(encoding='utf8'))
        if candidate['model'] not in ('conditional_yaw_and_course_v1','speed_sensitive_yaw_v2','coupled_motion_v1'):raise ValueError('unsupported heading model')
        parameters=motion_parameters(json.loads((ROOT/'output/live-motion-profile.json').read_text(encoding='utf8')),candidate)
        cases={'heading_quick_v1':((4,15.),(4,-30.),(4,15.)),
               'heading_retarget_v1':((4,90.),(2,-90.),(4,120.)),
               'heading_envelope_v1':((1,180.),(4,-180.),(-1,90.))}.get(args.program)
        interruptions={0:(8.,-30.),1:(8.,45.),2:(10.,30.)} if args.program=='heading_retarget_v1' else None
        if args.program=='route_training_v1':
            if args.route_catalog is None:raise ValueError('explicit source-bound route catalog required')
            heading_trial=RouteTrial(parameters,candidate['parameters'],ROOT,args.route_catalog,args.route_name,
                                     gear=args.route_gear,distance_km=args.route_distance_km,smooth_reference=args.smooth_route,
                                     narrow_proxy=args.narrow_proxy,transit_gear=args.transit_gear,
                                     stopping_error_bound=StoppingErrorEnvelope(candidate) if candidate.get('control_validation') else None,
                                     trajectory_error_bound=TrajectoryErrorEnvelope(json.loads(args.trajectory_envelope.read_text(encoding='utf8')),candidate) if args.trajectory_envelope else None)
            expected_map=heading_trial.map_name
        elif args.program=='turn_calibration':heading_trial=TurnCalibration(parameters,candidate['parameters'])
        elif args.program=='turn_history_calibration':
            if not frozen_plan or frozen_plan['schedule']!=[list(v) for v in A2_SCHEDULE]:
                raise ValueError('turn history schedule must match the frozen plan')
            heading_trial=TurnCalibration(parameters,candidate['parameters'],schedule=A2_SCHEDULE,offline_score=True)
        else:heading_trial=HeadingTrial(parameters,candidate['parameters'],cases=cases,interruptions=interruptions)
    if not args.execute or not 1<=args.wait_seconds<=900:raise ValueError('explicit bounded execution required')
    if any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in args.capture+args.run_name):
        raise ValueError('safe capture and run names required')
    folder=ROOT/'evidence/telemetry/trials'/args.capture
    if not folder.is_dir():raise ValueError('staged capture folder required')
    path=folder/(args.run_name+'.jsonl')
    if path.exists():raise ValueError('experiment already recorded; do not overwrite')
    io=BoundedInput(Win32Backend(WindowBinding(**json.loads((ROOT/'evidence/live-window.json').read_text())),stop_on_escape=True))
    builder=WorldBuilder(static_maps=load_default_static_maps());context=None;last_sequence=None
    start=None;initial=None;last=None;feedback=ControlFeedback();actions=0;samples=0;failure=None;stopped=False
    deadline=time.monotonic()+args.wait_seconds;stop_deadline=None;last_report=-math.inf;turn_sign=1
    last_fresh_monotonic=None;secondary_request=None
    def fresh():
        nonlocal context,last_sequence
        if (SOURCE/'pause.json').exists():raise RuntimeError('probe paused')
        try:f=json.loads((SOURCE/'snapshot.json').read_text(encoding='utf8'))
        except (OSError,json.JSONDecodeError):return None
        if (f.get('probe_sampling',{}).get('capture_limits') or {}).get('id')!=args.capture:return None
        if not f.get('battle_started') or f.get('sequence')==last_sequence:return None
        if start is None and f.get('probe_sampling',{}).get('capture_elapsed_wall_seconds',0)<2.5:return None
        try:w=builder.build(f,datetime.now(timezone.utc))
        except ValueError:
            if start is None:return None
            raise
        if not 0<=w.age_seconds<=.75:return None
        info=component_rows(f,'battleInfo')
        if frozen_plan:
            limits=dict((f.get('probe_sampling') or {}).get('capture_limits') or {})
            limits.setdefault('start_when','battle_active')
            if limits!=frozen_plan['capture_limits']:raise ValueError('unexpected frozen capture limits')
            if (len(info)!=1 or info[0].get('scenario')!=frozen_plan['scenario'] or info[0].get('isReplayPlaying') is not False):
                raise ValueError('frozen scenario binding mismatch')
            roster=f.get('roster_parameters') or []
            if (len(roster)!=2 or len({v.get('ui_id') for v in roster})!=2 or not any(v.get('ui_id')==w.own_id for v in roster)
                    or any(v.get('team_id') is None for v in roster) or len({v['team_id'] for v in roster})!=2):
                raise ValueError('expected one opponent in the frozen training room')
        own=next((s for s in w.ships if s.own),None)
        if start is None and (own is None or w.telegraph is None or w.rudder_command is None or w.speed_knots is None):return None
        if (len(info)!=1 or info[0].get('battleType')!='TrainingBattle' or not isinstance(info[0].get('scenario'),str) or
                str(f.get('game_version','')).split(',')[-1]!='13699633' or
                w.map_name!=expected_map or own is None or own.parameter_id!=4074714928 or not own.alive):
            raise ValueError('living Schlieffen in the bound training map required')
        key=(w.source_session,w.battle_serial,w.own_id,w.map_name,info[0]['scenario'])
        if context is not None and key!=context:raise ValueError('calibration context changed')
        context=key;last_sequence=w.sequence
        return w,f,own
    with path.open('x',encoding='utf8') as log:
        def emit(row):log.write(json.dumps(row,ensure_ascii=False)+'\n');log.flush()
        def apply(w,desired,phase):
            nonlocal actions
            current=Controls(w.telegraph,w.rudder_command)
            now=time.monotonic()
            key=feedback.preview_key(current,desired,w.sequence,now)
            if key:
                allowance=input_budget+12 if phase in ('failure_stop','envelope_stop','stop') else input_budget
                if actions>=allowance:raise RuntimeError('calibration navigation pulse budget exhausted')
                pressed_wall=time.time();io.key_pulse(key);actions+=1
                feedback.submitted(key,current,desired,w.sequence,time.monotonic())
                command_clock=w.game_clock+pressed_wall-datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc).timestamp()
                if heading_trial and heading_trial.previous_clock is not None:heading_trial.note_control(command_clock,after_key(current,key))
                emit({'kind':'input','sequence':w.sequence,'game_clock':w.game_clock,'key':key,
                      'phase':phase,'desired':asdict(desired),'number':actions,'wall_time':time.time(),
                      'pressed_wall_time':pressed_wall,'command_game_clock':command_clock})
        try:
            while time.monotonic()<deadline:
                io.check();item=fresh()
                if item is None:
                    if start is not None and time.monotonic()-last_fresh_monotonic>3:
                        raise RuntimeError('fresh own-motion observations stopped')
                    time.sleep(.025);continue
                w,f,own=item;last=item
                last_fresh_monotonic=time.monotonic()
                if own.map_xy is None or own.heading_degrees is None or not w.map_width_km or not w.map_height_km:
                    raise ValueError('own metric position and heading required')
                if start is None:
                    if abs(w.speed_knots)>.1 or w.telegraph!=0 or w.rudder_command!=0:
                        raise ValueError('initial stationary neutral state required')
                    if frozen_plan:
                        spawn=frozen_plan['spawn'];x=own.map_xy[0]*w.map_width_km;n=(1-own.map_xy[1])*w.map_height_km
                        if (math.hypot(x-spawn['x'],n-spawn['north'])>spawn['radius_km'] or
                                abs((own.heading_degrees-spawn['heading']+180)%360-180)>spawn['heading_tolerance_deg']):
                            emit(dict(kind='spawn_mismatch',x=x,north=n,heading_deg=own.heading_degrees))
                            raise ValueError('initial spawn outside frozen envelope')
                    left=f['probe_sampling']['capture_limits']['wall_seconds']-f['probe_sampling']['capture_elapsed_wall_seconds']
                    if left<duration+155:raise ValueError('insufficient original capture time for complete experiment')
                    secondary=decode_secondary_state(f)
                    if secondary['state']!='decoded_secondary_state':
                        raise ValueError('own secondary state unavailable')
                    if secondary['enabled'] and not frozen_plan:
                        if secondary_request is not None:
                            if w.game_clock-secondary_request>3:raise RuntimeError('secondary disable not acknowledged')
                            continue
                        io.key_pulse('p');secondary_request=w.game_clock
                        emit({'kind':'secondary_disabled_request','sequence':w.sequence});time.sleep(.5);continue
                    initial={'x':own.map_xy[0]*w.map_width_km,'north':(1-own.map_xy[1])*w.map_height_km,
                             'heading':own.heading_degrees,'hp':own.hp,'max_hp':own.max_hp}
                    bearing=math.degrees(math.atan2(w.map_width_km/2-initial['x'],w.map_height_km/2-initial['north']))
                    relative=(bearing-own.heading_degrees+180)%360-180
                    turn_sign=1 if relative>=0 else -1
                    start=w.game_clock;deadline=time.monotonic()+duration+155
                    emit({'kind':'started','context':context,'source_frame':w.sequence,'game_clock':start,
                          'initial':initial,'turn_sign':turn_sign,'program':program,'program_name':args.program,'maximum_input_pulses':input_budget,'stop_reserve_pulses':12,
                          'heading_transit_seconds':75. if args.program=='heading_envelope_v1' else 0.,
                          'weapon_fire_allowed':False,'map_dimensions':[w.map_width_km,w.map_height_km]})
                elapsed=w.game_clock-start;heading_review=None
                if heading_trial:
                    if args.program=='heading_envelope_v1' and elapsed<75.:
                        heading_trial.observe(w,own)
                        phase,desired,heading_review='heading_transit',Controls(4,0),{'purpose':'gain open-water clearance before large heading captures','remaining_s':75.-elapsed}
                    else:phase,desired,heading_review=heading_trial.update(w,own,frame=f)
                    for event in heading_trial.events:emit(event)
                    heading_trial.events.clear()
                else:phase,desired=phase_at(elapsed,turn_sign,program)
                x=own.map_xy[0]*w.map_width_km;n=(1-own.map_xy[1])*w.map_height_km
                boundary=min(x,w.map_width_km-x,n,w.map_height_km-n)
                nearby=any(s.entity_id!=own.entity_id and s.alive and s.distance_km is not None and s.distance_km<3 for s in w.ships)
                if boundary<(1. if args.program=='route_training_v1' else 4.) or nearby or own.hp<initial['hp']:
                    failure=failure or 'experimental envelope interrupted';phase='envelope_stop';desired=Controls(0,0)
                if elapsed>duration and phase!='stop':failure=failure or 'experiment active-time budget exceeded'
                if failure:phase='envelope_stop';desired=Controls(0,0)
                emit({'kind':'sample','sequence':w.sequence,'utc':f['utc'],'game_clock':w.game_clock,'elapsed':elapsed,
                      'phase':phase,'x_km':x,'north_km':n,'native_position':f['own_ship'].get('position'),
                      'map_xy':own.map_xy,'heading_degrees':own.heading_degrees,'speed_knots':w.speed_knots,
                      'speed_source':heading_trial.position_speed.speed_source if heading_trial else None,
                      'estimated_speed_knots':heading_trial.position_speed.speed_knots if heading_trial else None,
                      'n_points':heading_trial.position_speed.n_points if heading_trial else 0,
                      'obstructed':heading_trial.position_speed.obstructed if heading_trial else None,
                      'telegraph':w.telegraph,'rudder_command':w.rudder_command,'rudder_radians':w.rudder_radians,
                      'boundary_clearance_km':boundary,'desired':asdict(desired),'heading_control':heading_review})
                samples+=1;apply(w,desired,phase)
                if phase in ('stop','envelope_stop'):
                    if stop_deadline is None:stop_deadline=time.monotonic()+120
                    if w.telegraph==0 and w.rudder_command==0 and abs(w.speed_knots)<.05 and abs(w.rudder_radians)<.01:
                        stopped=True;break
                    if time.monotonic()>stop_deadline:raise RuntimeError('stop feedback timed out')
                if elapsed-last_report>=10:
                    print(json.dumps({'phase':phase,'elapsed':round(elapsed,1),'speed':round(w.speed_knots,2),
                                      'heading':round(own.heading_degrees,2),'rudder':w.rudder_command}),flush=True)
                    last_report=elapsed
            if not stopped:failure=failure or ('waiting_for_training_capture_timeout' if start is None else 'calibration_deadline_without_confirmed_stop')
        except Exception as error:
            failure=str(error);emit({'kind':'failure','reason':failure,'decision_context':getattr(heading_trial,'failure_context',None)})
        finally:
            if start is not None and not stopped and not io.cancel.is_set():
                try:
                    feedback.replan_missed_input=True
                    recovery_deadline=time.monotonic()+120;last_seen=time.monotonic()
                    while time.monotonic()<recovery_deadline:
                        io.check();item=fresh()
                        if item is None:
                            if time.monotonic()-last_seen>3:raise RuntimeError('no fresh stop-recovery observation')
                            time.sleep(.025);continue
                        last_seen=time.monotonic();w,f,own=item
                        apply(w,Controls(0,0),'failure_stop')
                        emit({'kind':'stop_recovery','sequence':w.sequence,'game_clock':w.game_clock,
                              'speed_knots':w.speed_knots,'telegraph':w.telegraph,'rudder_command':w.rudder_command})
                        if w.telegraph==0 and w.rudder_command==0 and abs(w.speed_knots)<.05 and abs(w.rudder_radians)<.01:stopped=True;break
                except Exception as error:emit({'kind':'stop_recovery_unavailable','reason':str(error)})
            io.release_all()
            report={'capture_id':args.capture,'run':args.run_name,'samples':samples,'actions':actions,
                    'failure':failure,'stopped_verified':stopped,'context':context,'initial':initial,
                    'weapon_fire_inputs':0,'program_seconds':duration,'program_name':args.program,
                    'runner_sha256':runner_digest}
            if heading_trial:report['route_results' if args.program=='route_training_v1' else 'heading_capture_results']=heading_trial.results
            (folder/(args.run_name+'-summary.json')).write_text(json.dumps(report,indent=2),encoding='utf8')
            print(json.dumps(report),flush=True)


if __name__=='__main__':main()
