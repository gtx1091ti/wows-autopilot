"""Bounded moving-target camera experiment; default single-placement/hold audit."""
import argparse,json,sys,time
from pathlib import Path
from math import hypot,atan2,pi
from collections import Counter
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder,component_rows
from wows_autopilot.target_motion import TargetMotionEstimator
from wows_autopilot.coarse_aim_points import ShipDimensions,PARTS
from wows_autopilot.moving_aim_request import moving_points,ProjectionExchange
from wows_autopilot.camera_trajectory import CameraTrajectory
from wows_autopilot.locked_aim_placement import LockedAimPlacement
from wows_autopilot.camera_response import wide_mouse_counts
from wows_autopilot.cadenced_aim import CadencedAim
from wows_autopilot.screen_point_servo import ScreenPointServo,acquisition_view_action
from wows_autopilot.weapon_ui import decode_main_ui
from wows_autopilot.windows_input import WindowBinding,Win32Backend,BoundedInput
from wows_autopilot.runtime_paths import probe_directory
SOURCE=probe_directory()

def read(path):
    try:return json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError):return None

def publish_projection_request(request):
    # The client briefly opens the destination without delete sharing on
    # Windows. Retry this same bounded write; do not renew its request deadline.
    temp=SOURCE/'projection-request.tmp';temp.write_text(json.dumps(request))
    for attempt in range(5):
        try:
            temp.replace(SOURCE/'projection-request.json');return
        except PermissionError:
            if attempt==4:raise
            time.sleep(.005)

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--execute',action='store_true');parser.add_argument('--lead',action='store_true')
    parser.add_argument('--run-name',default='moving-track');parser.add_argument('--seconds',type=int,default=90)
    parser.add_argument('--hold-seconds',type=float,default=12,help='Single placement per part, then zero-input observation; 0 explicitly selects the older tracking experiment')
    parser.add_argument('--preaim-refresh',type=float,default=0,help='Enable independent preaim revisions at this interval (at least 0.8 seconds); requires --hold-seconds 0')
    parser.add_argument('--stable-motion',action=argparse.BooleanOptionalAction,default=True,
        help='Preaim uses constant-speed hypotheses without acceleration extrapolation; --no-stable-motion is archived-baseline comparison only')
    parser.add_argument('--allow-stationary',action='store_true',help='Permit a verified stationary training target')
    parser.add_argument('--target-ship',choices=('PJSB018_Yamato_1944','PGSB210_Schlieffen'),default='PJSB018_Yamato_1944')
    parser.add_argument('--target-ui-id',type=int,help='Decision-selected visible target identity; never substitute a different ship')
    parser.add_argument('--parts',nargs='+',choices=PARTS,help='Only visit these selected parts')
    args=parser.parse_args()
    parts=tuple(args.parts or PARTS)
    if args.target_ui_id is not None and args.target_ui_id<=0:raise ValueError('positive target UI identity required')
    if args.hold_seconds and (args.lead or not 3<=args.hold_seconds<=30):raise ValueError('hold test requires 3..30 seconds and no lead')
    if args.preaim_refresh and (args.hold_seconds or not .8<=args.preaim_refresh<=5):raise ValueError('cadenced preaim requires hold-seconds 0 and interval 0.8..5')
    if not 20<=args.seconds<=240 or not args.run_name or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in args.run_name):raise ValueError('invalid run bounds/name')
    plan=read(ROOT/'output/fire-control-live-trial-plan.json');identity=plan['capture_id']
    if plan.get('experiment')!='moving_target_anchors':raise ValueError('arm moving experiment first')
    if args.execute and (not plan.get('camera_inputs_authorized') or plan.get('manual_restart_pending')):raise ValueError('camera control/restart not ready')
    folder=ROOT/'evidence/telemetry/trials'/identity;folder.mkdir(exist_ok=True)
    path=folder/(args.run_name+'.jsonl');motion_path=folder/(args.run_name+'-motion.jsonl')
    if path.exists() or motion_path.exists():raise ValueError('run already exists')
    schema=read(ROOT/'assets/ui/13699633/weapon-ui-schema.json');ship=read(ROOT/'assets/parameters/13699633'/f'{args.target_ship}.json')
    camera_calibration=read(ROOT/'output/camera-response-calibration.json') or {}
    wide_calibration=read(ROOT/'output/wide-camera-response-calibration.json') or {}
    dims=ShipDimensions(ship['raw_ship']['A_Hull']['size'][0],ship['raw_ship']['A_Hull']['deckHeight'],0.,'GameParams coarse anchor dimensions',ship['parameter_id'])
    io=BoundedInput(Win32Backend(WindowBinding(**read(ROOT/'evidence/live-window.json')))) if args.execute else None
    builder=WorldBuilder();estimator=TargetMotionEstimator(stable_constant_velocity=args.stable_motion,scoring_horizon=6 if args.stable_motion else 2);exchange=ProjectionExchange(identity)
    trajectory=CameraTrajectory();servo=ScreenPointServo();world=frame=None;estimates={};context=None
    placement=LockedAimPlacement(args.hold_seconds) if args.hold_seconds else None
    cadence=CadencedAim(args.preaim_refresh) if args.preaim_refresh else None
    target_id=None;part_index=0;phase='acquire';phase_started=None;pending_zoom=None;x_sent=False;acquire_since=None
    last_full=None;last_fast=None;last_goal=None;last_key=None;generation=0;selected_signature=None
    started=time.monotonic();active=None;wall_anchor=None;game_anchor=None;inputs=0;packets=0;failure=None
    results=[];part_rows=[];models=Counter();maximum_speed=0.;latencies=[]
    print(json.dumps({'capture_id':identity,'lead':args.lead,'execute':args.execute,'log':str(path)}),flush=True)
    try:
        with path.open('x',encoding='utf-8') as output,motion_path.open('x',encoding='utf-8') as moves:
            while time.monotonic()-started<900:
                now=time.monotonic()
                if active is not None and now-active>=args.seconds:break
                if (SOURCE/'pause.json').exists():
                    trajectory.halt()
                    acknowledgment=read(SOURCE/'paused-status.json') or {}
                    if (acknowledgment.get('capture_limits') or {}).get('id')==identity:
                        failure='capture already stopped';break
                    if active is not None:break
                    time.sleep(.02);continue
                if io and io.backend.user.GetAsyncKeyState(0x1B)&0x8000:raise RuntimeError('Escape stop requested')
                delta=trajectory.step(now)
                if placement and phase=='track':delta=placement.step(now)
                if cadence and phase=='track':delta=cadence.step(now)
                if delta and io:
                    io.aim_step(*delta)
                    owner=placement if placement and phase=='track' else trajectory
                    if cadence and phase=='track':owner=cadence
                    owner.committed(delta,time.monotonic());inputs+=1;packets+=1
                    moves.write(json.dumps({'time':now,'delta':delta,'source':world.sequence if placement or cadence else trajectory.last_sequence,'key':owner.key})+'\n')
                try:stamp=(SOURCE/'snapshot.json').stat().st_mtime_ns
                except OSError:time.sleep(.004);continue
                if stamp!=last_full:
                    candidate=read(SOURCE/'snapshot.json')
                    # A file write can change mtime after its JSON was already
                    # read. Frame identity, not mtime, defines a new observation.
                    same_frame=candidate and frame and all(candidate.get(k)==frame.get(k) for k in ('session','battle_serial','sequence'))
                    if same_frame:last_full=stamp
                    if candidate and not same_frame and (candidate.get('probe_sampling',{}).get('capture_limits') or {}).get('id')==identity:
                        frame=candidate;world=builder.build(frame);last_full=stamp
                        if active is None:active=now;context=(world.source_session,world.battle_serial)
                        if (world.source_session,world.battle_serial)!=context:raise ValueError('battle changed')
                        wall_anchor=time.monotonic();game_anchor=world.game_clock+world.age_seconds
                        info=component_rows(frame,'battleInfo')[0];own=next(s for s in world.ships if s.own)
                        selected=component_rows(frame,'selfVehicle')
                        if str(frame['game_version']).split(',')[-1]!=schema['build'] or info.get('battleType')!='TrainingBattle' or info.get('isReplayPlaying') is not False:raise ValueError('requires current-build live training battle')
                        if not own.alive or world.speed_knots is None or abs(world.speed_knots)>.1:raise ValueError('own ship must remain alive and stopped')
                        if len(selected)!=1 or selected[0].get('selectedWeapon')!=0:raise ValueError('main battery must be selected')
                        estimates=estimator.update(world)
                        raw={s['uiId']:s for s in frame['visible_ships']}
                        candidates=[e for i,e in estimates.items() if raw.get(i,{}).get('parameter_binding',{}).get('parameter_id')==ship['parameter_id']
                                    and (args.target_ui_id is None or i==args.target_ui_id)]
                        if target_id is None and candidates:
                            choice=max(candidates,key=lambda e:hypot(*e.velocity_for()))
                            if args.allow_stationary or hypot(*choice.velocity_for())>.005:target_id=choice.target_id;phase_started=world.game_clock
                        if target_id is not None and target_id not in estimates:raise ValueError('moving target lost or history reset')
                if world is None or target_id is None:time.sleep(.004);continue
                now_game=game_anchor+time.monotonic()-wall_anchor
                if now_game-world.game_clock>1:raise ValueError('battle observation stale')
                camera=component_rows(frame,'camera')[0];stage=component_rows(frame,'stage')[0]
                if camera.get('isTactical') or camera.get('observing'):raise ValueError('camera mode unavailable')
                if io:io.check()
                if pending_zoom is not None:
                    if camera.get('isBinocular')==pending_zoom['desired']:
                        pending_zoom=None;servo=ScreenPointServo();last_goal=None
                    elif now_game-pending_zoom['at']>3:raise ValueError('zoom not acknowledged')
                    else:time.sleep(.004);continue
                if camera.get('isAnimating'):
                    if (placement or cadence) and phase=='track':raise ValueError('camera animation during preaim test')
                    trajectory.halt();time.sleep(.004);continue
                locked=decode_main_ui(frame,schema).get('main_lock_candidate_ids',[])
                if (phase=='acquire' and camera.get('isBinocular') is False and trajectory.key is not None
                    and trajectory.key[3]=='turn_wide' and trajectory.finished(time.monotonic())
                    and all(trajectory.sent[i]==round(trajectory.goal[i]) for i in (0,1))):
                    trajectory.halt();last_goal=None;last_key=None
                if (phase=='acquire' and camera.get('isBinocular') is False and trajectory.key is not None
                    and trajectory.key[3]=='track_wide' and trajectory.finished(time.monotonic())
                    and all(trajectory.sent[i]==round(trajectory.goal[i]) for i in (0,1))):
                    # Finish the complete coarse stroke, then zoom directly.
                    # No wait-for-feedback correction bursts in wide view.
                    trajectory.halt()
                    if io:io.key_pulse('shift');inputs+=1
                    pending_zoom={'desired':True,'at':now_game};last_goal=None
                    output.write(json.dumps({'frame':world.sequence,'target_id':target_id,'part':parts[part_index],
                        'phase':phase,'route':'zoom_in_after_wide_trajectory','game_clock':now_game,'input':{'key':'shift'}})+'\n')
                    output.flush();continue
                if phase=='track' and locked!=[target_id]:
                    if placement:raise ValueError('lock lost during single-placement test')
                    if cadence:cadence.halt()
                    phase='acquire';phase_started=now_game;last_goal=None;trajectory.halt();servo=ScreenPointServo();part_rows=[]
                if (placement or cadence) and phase=='acquire' and locked==[target_id] and camera.get('isBinocular') is True:
                    # Lock already owns target following. Do not first chase the
                    # center to convergence before issuing the intended part.
                    phase='track';phase_started=now_game;last_goal=None;trajectory.halt();part_rows=[]
                if (placement or cadence) and phase=='track' and camera.get('isBinocular') is not True:raise ValueError('scope changed during preaim test')
                if phase=='acquire' and now_game-phase_started>30:raise ValueError('moving target acquisition deadline')
                estimate=estimates[target_id];speed=hypot(*estimate.velocity_for());maximum_speed=max(maximum_speed,speed)
                signature=(world.sequence,target_id,phase,part_index)
                if cadence:signature+=(time.monotonic()>=cadence.next_review,)
                if signature!=last_goal:
                    flight=0.
                    if args.lead and phase=='track':
                        aim=component_rows(frame,'aimAssist')
                        if len(aim)!=1 or not isinstance(aim[0].get('collisionTime'),(int,float)) or aim[0]['collisionTime']<=0:raise ValueError('flight time unavailable')
                        flight=aim[0]['collisionTime']
                    decision=moving_points(world,estimate,dims,now_game,projection_delay=min(.25,max(.04,exchange.last_latency or .1)),
                        flight_time=flight,locked_target_id=target_id if locked==[target_id] else None,flight_time_source_frame=world.sequence)
                    request=exchange.request(world,decision,now_game)
                    if request is not None:
                        publish_projection_request(request);last_goal=signature
                try:stamp=(SOURCE/'projection-snapshot.json').stat().st_mtime_ns
                except OSError:time.sleep(.004);continue
                if stamp==last_fast:time.sleep(.004);continue
                packet=read(SOURCE/'projection-snapshot.json')
                if not packet:time.sleep(.004);continue
                if isinstance(packet.get('game_clock'),(int,float)) and packet['game_clock']>now_game:
                    # The fast channel can arrive just ahead of our extrapolated
                    # full-frame clock. Retry the same reply once time catches up.
                    time.sleep(.004);continue
                last_fast=stamp;reply=exchange.accept(packet,now_game)
                if reply is None:continue
                latencies.append(reply['observed_latency_seconds']);models[estimate.selected_model]+=1
                name='body' if phase=='acquire' else parts[part_index]
                point=next(p for p in reply['projection']['points'] if p['name']==name);screen=point.get('screen',{});p=screen.get('position',{})
                xy=(p['x'],p['y']) if 'x' in p and 'y' in p else None
                route=acquisition_view_action(camera.get('isBinocular') is True,screen.get('behindCamera') is True,xy,
                    (stage['width'],stage['height']),acquiring=phase=='acquire',
                    wide_frustum_angle=camera.get('frustumAngle'),binocular_frustum_angle=camera_calibration.get('binocular_frustum_angle'))
                if (phase=='acquire' and camera.get('isBinocular') is False and trajectory.key is not None
                    and trajectory.key[3] in ('track_wide','turn_wide')):route=trajectory.key[3]
                entry={'frame':world.sequence,'projection_tick':reply['projection_tick'],'target_id':target_id,'part':parts[part_index],
                    'phase':phase,'route':route,'game_clock':now_game,'speed_km_s':speed,'model':estimate.selected_model,
                    'decision':reply['decision'],'projection':point,'latency_seconds':reply['observed_latency_seconds'],'locked_ids':locked,'input':None}
                if cadence and phase=='track':
                    if xy is None or screen.get('behindCamera'):raise ValueError('preaim projection unavailable')
                    error=(xy[0]-stage['width']/2,xy[1]-stage['height']/2);mono=time.monotonic()
                    age=max(0.,now_game-reply['projected_at_game_clock'])
                    entry['cadence']=cadence.observe((target_id,parts[part_index]),reply['projection_tick'],error,mono-age,mono)
                    entry['error_ui_pixels']=hypot(*error);entry['controller_state']=cadence.state
                    part_rows.append({'error_ui_pixels':hypot(*error),'moving':speed>.005,'locked':locked==[target_id]})
                    output.write(json.dumps(entry)+'\n');output.flush();moves.flush()
                    if now_game-phase_started>=8 and cadence.state!='moving':
                        result={'part':parts[part_index],'target_id':target_id,'observations':len(part_rows),
                            'within_4_pixels':sum(r['error_ui_pixels']<=4 for r in part_rows),
                            'correct_lock_observations':sum(r['locked'] for r in part_rows),
                            'errors_ui_pixels':[r['error_ui_pixels'] for r in part_rows]}
                        results.append(result);print(json.dumps(result),flush=True)
                        part_index+=1;phase_started=now_game;last_goal=None;part_rows=[];cadence.halt()
                        if part_index==len(parts):break
                    continue
                if placement and phase=='track':
                    if xy is None or screen.get('behindCamera'):raise ValueError('part projection unavailable')
                    error=(xy[0]-stage['width']/2,xy[1]-stage['height']/2)
                    age=max(0.,now_game-reply['projected_at_game_clock']);mono=time.monotonic()
                    entry['placement']=placement.observe((target_id,parts[part_index]),reply['projection_tick'],error,mono-age,mono)
                    entry['placement_state']=placement.state
                    target=next(s for s in world.ships if s.entity_id==target_id)
                    marker=frame['components']['visible_entities'].get(str(target_id),{}).get('screenPosition',{})
                    entry['hold_observation']={'projected_part_error_ui_pixels':list(error),'native_marker':marker,
                        'stage_size_ui_pixels':[stage['width'],stage['height']],
                        'target_map_xy':target.map_xy,'target_heading_degrees':target.heading_degrees,
                        'target_distance_km':target.distance_km,'camera_yaw':camera.get('yaw'),
                        'camera_frustum_angle':camera.get('frustumAngle'),'input_events_total':inputs,
                        'input_packets_since_hold':placement.packets-placement.hold_packets if placement.hold_packets is not None else None}
                    if placement.state=='holding':part_rows.append(entry['hold_observation'])
                    output.write(json.dumps(entry)+'\n');output.flush();moves.flush()
                    if placement.completed(mono):
                        result={'part':parts[part_index],'target_id':target_id,'hold_seconds':mono-placement.hold_started,
                            'hold_input_packets':placement.packets-placement.hold_packets,'observations':part_rows,
                            'first_placement_error_ui_pixels':part_rows[0]['projected_part_error_ui_pixels'] if part_rows else None,
                            'relative_hold_accuracy_verified':False}
                        results.append(result);print(json.dumps({'part':parts[part_index],'hold_input_packets':result['hold_input_packets'],'observations':len(part_rows)}),flush=True)
                        part_index+=1;phase_started=now_game;last_goal=None;part_rows=[]
                        if part_index==len(parts):break
                    continue
                if route in ('zoom_in','zoom_out'):
                    trajectory.halt()
                    if io:io.key_pulse('shift');inputs+=1
                    pending_zoom={'desired':route=='zoom_in','at':now_game};entry['input']={'key':'shift'}
                elif route=='turn_wide':
                    own=next(s for s in world.ships if s.own);target=next(s for s in world.ships if s.entity_id==target_id)
                    dx=target.metric_xz_km[0]-own.metric_xz_km[0];dz=target.metric_xz_km[1]-own.metric_xz_km[1]
                    bearing_error=(atan2(dx,dz)-camera['yaw']+pi)%(2*pi)-pi
                    response=wide_calibration['axes']['x']['radians_per_count']
                    trajectory.scale=(1.,1.);observation_age=max(0.,now_game-reply['projected_at_game_clock'])
                    entry['trajectory']=trajectory.observe((target_id,phase,part_index,'turn_wide',0),reply['projection_tick'],
                        (bearing_error/response,0.),time.monotonic()-observation_age,time.monotonic(),calibrate=False)
                    entry['response_mode']='wide_bearing_angular'
                elif route=='wait_projection':
                    trajectory.halt();raise ValueError('target requires unsupported initial bearing capture; put targets in forward wide view')
                else:
                    control=servo.update((target_id,phase,part_index,route),reply['projection_tick'],xy,(stage['width'],stage['height']))
                    error=(xy[0]-stage['width']/2,xy[1]-stage['height']/2);key=(target_id,phase,part_index,route)
                    if key!=last_key:
                        last_key=key;generation=0
                        if route=='track_wide':
                            counts=wide_mouse_counts(error,(stage['width'],stage['height']),camera['frustumAngle'],wide_calibration)
                            trajectory.scale=tuple(error[i]/counts[i] if abs(counts[i])>1e-9 else 1. for i in (0,1))
                        else:trajectory.scale=tuple(camera_calibration.get('pixels_per_count_medians',(1.2628,.523)))
                    if route!='track_wide' and trajectory.correction_exhausted(time.monotonic()) and control['state']=='moving':
                        if generation>=2:raise ValueError('moving trajectory replan limit reached')
                        generation+=1;trajectory.halt();entry['new_decision_reason']='correction bound exhausted'
                    observation_age=max(0.,now_game-reply['projected_at_game_clock'])
                    entry['trajectory']=trajectory.observe((*key,generation),reply['projection_tick'],error,time.monotonic()-observation_age,time.monotonic(),calibrate=route!='track_wide')
                    entry['response_mode']='wide_angular' if route=='track_wide' else 'binocular_pixels'
                    entry['control']=control
                    if phase=='acquire' and control['state']=='settled' and trajectory.finished(time.monotonic()):
                        if locked==[target_id]:phase='track';phase_started=now_game;last_goal=None;part_rows=[];servo=ScreenPointServo();trajectory.halt()
                        else:
                            if acquire_since is None:acquire_since=now_game
                            if now_game-acquire_since>=2 and not x_sent:
                                if io:io.key_pulse('x');inputs+=1
                                x_sent=True;entry['input']={'key':'x'}
                    elif phase=='track':
                        part_rows.append({'error_ui_pixels':hypot(*error),'moving':speed>.005,'locked':locked==[target_id]})
                        if now_game-phase_started>=6:
                            result={'part':parts[part_index],'target_id':target_id,'observations':len(part_rows),
                                'within_4_pixels':sum(r['error_ui_pixels']<=4 for r in part_rows),'moving_observations':sum(r['moving'] for r in part_rows),
                                'correct_lock_observations':sum(r['locked'] for r in part_rows),'errors_ui_pixels':[r['error_ui_pixels'] for r in part_rows]}
                            results.append(result);print(json.dumps(result),flush=True)
                            part_index+=1;phase_started=now_game;last_goal=None;part_rows=[];servo=ScreenPointServo();trajectory.halt()
                            if part_index==len(parts):output.write(json.dumps(entry)+'\n');break
                output.write(json.dumps(entry)+'\n');output.flush();moves.flush()
    except Exception as error:failure=str(error)
    finally:
        trajectory.halt()
        if placement:placement.halt()
        if cadence:cadence.halt()
        report={'capture_id':identity,'lead_enabled':args.lead,'parts':results,'target_id':target_id,'failure':failure,
            'single_placement_hold_seconds':args.hold_seconds,
            'preaim_refresh_interval_seconds':args.preaim_refresh,
            'stable_motion_profile':args.stable_motion,
            'preaim_decision_times_monotonic':cadence.decision_times if cadence else [],
            'finished_all_parts':len(results)==len(parts),'maximum_observed_speed_game_km_s':maximum_speed,
            'selected_models':dict(models),'projection_latencies_seconds':latencies,'input_events':inputs,'mouse_packets':packets,
            'firing_or_navigation_inputs':0,'actual_weapon_hits_verified':False,'log':str(path)}
        summary_path=folder/(args.run_name+'-summary.json')
        summary_path.write_text(json.dumps(report,indent=2))
        print(json.dumps({'summary':str(summary_path),'failure':failure,'finished_all_parts':report['finished_all_parts'],
            'completed_parts':len(results),'input_events':inputs,'mouse_packets':packets,
            'preaim_decisions':len(report['preaim_decision_times_monotonic']),
            'firing_or_navigation_inputs':0,'actual_weapon_hits_verified':False}),flush=True)

if __name__=='__main__':main()
