"""Opt-in training camera/lock experiment. No navigation, firing or consumables."""
import argparse,json,sys,time
from pathlib import Path
from datetime import datetime,timezone
from math import atan2,degrees
from collections import Counter
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder,component_rows
from wows_autopilot.coarse_aim_points import ShipDimensions,world_anchors,PARTS
from wows_autopilot.screen_point_servo import ScreenPointServo,smooth_steps,acquisition_view_action
from wows_autopilot.camera_trajectory import CameraTrajectory
from wows_autopilot.projection_pair import compare_projection_pair
from wows_autopilot.weapon_ui import decode_main_ui
from wows_autopilot.windows_input import BoundedInput,Win32Backend,WindowBinding
SOURCE=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe')

def read(path):
    try:return json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError):return None

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--execute',action='store_true');parser.add_argument('--run-name',default='camera-lab');parser.add_argument('--reverse-targets',action='store_true');parser.add_argument('--target-limit',type=int);parser.add_argument('--audit-hoop',action='store_true');args=parser.parse_args()
    if args.target_limit is not None and not 1<=args.target_limit<=5:raise ValueError('target limit outside 1..5')
    if not args.run_name or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in args.run_name):raise ValueError('invalid run name')
    plan=read(ROOT/'output/fire-control-live-trial-plan.json');capture_id=plan['capture_id']
    if plan.get('experiment')!='static_multi_target_anchors':raise ValueError('wrong armed experiment')
    if args.execute and not plan.get('camera_inputs_authorized'):raise ValueError('camera control not authorized')
    if args.execute and plan.get('manual_restart_pending'):raise ValueError('waiting for user to return control after restart')
    binding=WindowBinding(**read(ROOT/'evidence/live-window.json'))
    io=BoundedInput(Win32Backend(binding)) if args.execute else None
    schema=read(ROOT/'assets/ui/13699633/weapon-ui-schema.json')
    ship=read(ROOT/'assets/parameters/13699633/PJSB018_Yamato_1944.json')
    dims=ShipDimensions(ship['raw_ship']['A_Hull']['size'][0],ship['raw_ship']['A_Hull']['deckHeight'],0.,'current-build GameParams; coarse center-plane anchors')
    out=ROOT/'evidence/telemetry/trials'/capture_id;out.mkdir(exist_ok=True)
    builder=WorldBuilder();servo=ScreenPointServo();target_ids=None;target_index=part_index=0
    trajectory=CameraTrajectory();last_mtime=None;mouse_packets=0
    last_plan_key=None;plan_generation=0
    pending_result=None;sampled_hoop=None
    phase='acquire';context=None;last=None;points=None;request_id=None;phase_started=None
    capture_start=None;start=time.monotonic();results=[];inputs=0;failure=None;acquire_since=None;x_sent=False;pending_zoom=None
    log=out/(args.run_name+'.jsonl')
    if log.exists():raise ValueError('camera lab already recorded')
    print(json.dumps({'capture_id':capture_id,'execute':args.execute,'log':str(log)}),flush=True)
    try:
        with log.open('x',encoding='utf-8') as stream, (out/(args.run_name+'-motion.jsonl')).open('x',encoding='utf-8') as moves:
            while time.monotonic()-start<900:
                if io and io.backend.user.GetAsyncKeyState(0x1B) & 0x8000:raise RuntimeError('Escape stop requested')
                if capture_start is not None and time.monotonic()-capture_start>290:break
                if (SOURCE/'pause.json').exists():
                    trajectory.halt()
                    if capture_start is not None:break
                    time.sleep(.1);continue
                mono=time.monotonic();delta=trajectory.step(mono)
                if delta and io:
                    io.aim_step(*delta);trajectory.committed(delta,time.monotonic());inputs+=1;mouse_packets+=1
                    moves.write(json.dumps({'monotonic':mono,'delta':delta,'source_frame':trajectory.last_sequence,'key':trajectory.key})+'\n')
                try:mtime=(SOURCE/'snapshot.json').stat().st_mtime_ns
                except OSError:time.sleep(.004);continue
                if mtime==last_mtime:time.sleep(.004);continue
                f=read(SOURCE/'snapshot.json')
                if not f or (f.get('probe_sampling',{}).get('capture_limits') or {}).get('id')!=capture_id:
                    time.sleep(.1);continue
                last_mtime=mtime
                identity=(f['session'],f['battle_serial'],f['sequence'])
                if identity==last:time.sleep(.004);continue
                w=builder.build(f);last=identity
                if context is None:context=identity[:2];capture_start=time.monotonic()
                if identity[:2]!=context:raise ValueError('battle changed')
                info=component_rows(f,'battleInfo')[0];own=next(s for s in w.ships if s.own)
                selected=component_rows(f,'selfVehicle')
                if str(f.get('game_version','')).split(',')[-1]!=schema['build']:raise ValueError('client build differs from calibrated camera experiment')
                if info.get('battleType')!='TrainingBattle' or info.get('scenario')!='ST_Test':raise ValueError('requires armor training scenario')
                if not own.alive:raise ValueError('own ship is not alive')
                if len(selected)!=1 or selected[0].get('selectedWeapon')!=0:raise ValueError('select main battery before the camera experiment')
                if abs(w.speed_knots or 0)>.1:raise ValueError('own ship must be stopped')
                enemies=[s for s in w.ships if s.alive and s.team_id!=own.team_id and s.metric_xz_km]
                if not enemies:raise ValueError('no visible targets')
                raw={s['uiId']:s for s in f['visible_ships']}
                if target_ids is None:
                    target_ids=sorted((s.entity_id for s in enemies if raw[s.entity_id].get('parameter_binding',{}).get('parameter_id')==ship['parameter_id']),reverse=args.reverse_targets)
                    if len(target_ids)<2:raise ValueError('requires multiple visible Yamato targets')
                    if args.target_limit is not None:target_ids=target_ids[:args.target_limit]
                    phase_started=w.game_clock
                if target_index>=len(target_ids):break
                target=next((s for s in enemies if s.entity_id==target_ids[target_index]),None)
                if target is None:raise ValueError('requested target lost')
                if w.game_clock-phase_started>35:raise ValueError('target/part acquisition deadline')
                camera=component_rows(f,'camera')[0];stage=component_rows(f,'stage')[0]
                if io:io.check()
                entry={'sequence':w.sequence,'target_id':target.entity_id,'phase':phase,'part':PARTS[part_index],'action':None}
                if camera.get('isTactical') or camera.get('observing'):raise ValueError('camera mode not available for aiming')
                if pending_zoom is not None:
                    if camera.get('isBinocular')==pending_zoom['desired']:pending_zoom=None;servo=ScreenPointServo()
                    elif w.game_clock-pending_zoom['sent_at']>3:raise ValueError('camera zoom was not acknowledged')
                    else:
                        stream.write(json.dumps(dict(entry,state='waiting_for_zoom_ack'))+'\n');stream.flush();continue
                if camera.get('isAnimating'):trajectory.halt();continue
                if points is None:
                    center=(target.metric_xz_km[0]/w.native_unit_km,0.,target.metric_xz_km[1]/w.native_unit_km)
                    points=world_anchors(dims,center,target.heading_degrees*3.141592653589793/180,1/15)
                    points['body']=(center[0],dims.deck_height*.55/15,center[2])
                    request_id=capture_id+':'+str(target.entity_id)+':'+str(w.sequence)
                request={'capture_id':capture_id,'session':w.source_session,'battle_serial':w.battle_serial,
                    'source_sequence':w.sequence,'request_id':request_id,
                    'points':[{'name':name,'position':dict(zip(('x','y','z'),p))} for name,p in points.items()]}
                temp=SOURCE/'projection-request.tmp';temp.write_text(json.dumps(request));temp.replace(SOURCE/'projection-request.json')
                projection=f.get('point_projection') or {}
                if projection.get('request_id')!=request_id or projection.get('state')!='projected_observations':continue
                name='body' if phase=='acquire' else PARTS[part_index]
                point=next((p for p in projection['points'] if p['name']==name),None)
                if not point or 'screen' not in point:raise ValueError('point projection unavailable')
                screen=point['screen'];locked=decode_main_ui(f,schema).get('main_lock_candidate_ids',[])
                entry.update(locked_ids=locked,projection=point,hoop=f['own_ship']['fire_control']['hoop'])
                if phase in ('part','audit') and locked!=[target.entity_id]:
                    phase='acquire';acquire_since=None;x_sent=False;servo=ScreenPointServo();trajectory.halt()
                    points=None;pending_result=None
                    stream.write(json.dumps(dict(entry,state='reacquire_lock'))+'\n');stream.flush();continue
                if phase=='audit':
                    pending_result['hoop_projection_comparison']=compare_projection_pair(projection,PARTS[part_index],
                        sampled_hoop,f['own_ship']['fire_control']['hoop']['hitPos'])
                    pending_result['audit_sequence']=w.sequence
                    results.append(pending_result);print(json.dumps(pending_result),flush=True)
                    entry['projection_comparison']=pending_result['hoop_projection_comparison']
                    pending_result=None;sampled_hoop=None;part_index+=1;phase='part'
                    phase_started=w.game_clock;servo=ScreenPointServo();trajectory.halt()
                    if part_index==len(PARTS):
                        part_index=0;target_index+=1;phase='acquire';points=None;acquire_since=None;x_sent=False
                    stream.write(json.dumps(entry)+'\n');stream.flush();continue
                p=screen.get('position',{});xy=(p['x'],p['y']) if 'x' in p and 'y' in p else None
                route=acquisition_view_action(camera.get('isBinocular') is True,screen.get('behindCamera') is True,
                    xy,(stage['width'],stage['height']),acquiring=phase=='acquire')
                entry['view_route']=route
                if route in ('zoom_in','zoom_out'):
                    trajectory.halt()
                    desired=route=='zoom_in'
                    if io:io.key_pulse('shift');inputs+=1
                    pending_zoom={'desired':desired,'sent_at':w.game_clock}
                    entry['action']={'key':'shift','desired_binocular':desired}
                    stream.write(json.dumps(entry)+'\n');stream.flush();continue
                if route=='wait_projection':trajectory.halt();continue
                if route=='turn_wide':
                    dx=target.metric_xz_km[0]-own.metric_xz_km[0];dz=target.metric_xz_km[1]-own.metric_xz_km[1]
                    error=(atan2(dx,dz)-camera['yaw']+3.141592653589793)%(2*3.141592653589793)-3.141592653589793
                    control={'state':'turn_to_target','delta':(80 if error>0 else -80,0)}
                    error_pixels=(error*stage['width']/camera['frustumAngle'],0.)
                else:
                    servo.gain=.50 if route=='track_wide' else .30
                    servo.max_step=80 if route=='track_wide' else 60
                    control=servo.update((target.entity_id,phase,name,camera.get('isBinocular')),w.sequence,xy,(stage['width'],stage['height']))
                    error_pixels=(xy[0]-stage['width']/2,xy[1]-stage['height']/2)
                entry['control']=control
                mono=time.monotonic()
                plan_key=(target.entity_id,phase,name,route)
                if plan_key!=last_plan_key:last_plan_key=plan_key;plan_generation=0
                if trajectory.correction_exhausted(mono) and control['state']=='moving':
                    if plan_generation>=2:raise ValueError('bounded camera replans exhausted')
                    plan_generation+=1;trajectory.halt();entry['decision']='new trajectory after correction bound reached'
                entry['plan_generation']=plan_generation
                entry['trajectory']=trajectory.observe((*plan_key,plan_generation),w.sequence,
                    error_pixels,mono-w.age_seconds,mono)
                if control['state']=='settled' and trajectory.finished(mono):
                    if phase=='acquire':
                        if locked==[target.entity_id]:phase='part';phase_started=w.game_clock;servo=ScreenPointServo();trajectory.halt()
                        else:
                            if acquire_since is None:acquire_since=w.game_clock
                            if w.game_clock-acquire_since>=2 and not x_sent:
                                if io:io.key_pulse('x');inputs+=1
                                entry['action']={'key':'x'};x_sent=True
                    else:
                        result={'target_id':target.entity_id,'part':PARTS[part_index],'sequence':w.sequence,
                            'error_ui_pixels':control['error_ui_pixels'],'world_point_native':points[PARTS[part_index]],
                            'actual_lock_id':locked[0],'projected_anchor_settled':True,'anatomical_accuracy_live_verified':False}
                        if args.audit_hoop:
                            pending_result=result;sampled_hoop=dict(f['own_ship']['fire_control']['hoop']['hitPos'])
                            points.pop('body',None);points['predicted_hit']=tuple(sampled_hoop[a] for a in ('x','y','z'))
                            request_id=capture_id+':'+str(target.entity_id)+':audit:'+str(w.sequence)
                            phase='audit';trajectory.halt()
                            stream.write(json.dumps(dict(entry,state='anchor_settled_waiting_for_hoop_projection'))+'\n');stream.flush();continue
                        results.append(result);print(json.dumps(result),flush=True)
                        part_index+=1;phase_started=w.game_clock;servo=ScreenPointServo();trajectory.halt()
                        if part_index==len(PARTS):
                            part_index=0;target_index+=1;phase='acquire';points=None;acquire_since=None;x_sent=False
                stream.write(json.dumps(entry)+'\n');stream.flush();moves.flush()
    except Exception as error:failure=str(error)
    finally:
        trajectory.halt()
        summary={'capture_id':capture_id,'targets':target_ids,'settled_points':results,'input_actions':inputs,'failure':failure,
            'all_requested_points_settled':bool(target_ids) and len(results)==len(target_ids)*len(PARTS),
            'no_firing_or_navigation_inputs':True,'model_to_native_scale_assumption':1/15,
            'anatomical_accuracy_live_verified':False,'log':str(log),'sampling_retains_original_capture_deadline':True,
            'mouse_packets':mouse_packets,'continuous_executor':True,'bounded_correction_per_observation_counts':12,
            'bounded_total_correction_counts':60,'hoop_projection_audit_requested':args.audit_hoop}
        (out/(args.run_name+'-summary.json')).write_text(json.dumps(summary,indent=2));print(json.dumps(summary),flush=True)

if __name__=='__main__':main()
