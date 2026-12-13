"""Bounded structural projection lab; optional explicit camera-only part test."""
import argparse,json,sys,time,hashlib
from math import hypot
from collections import Counter
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder,component_rows
from wows_autopilot.moving_aim_request import ProjectionExchange
from wows_autopilot.projection_geometry import calibration_points,reconstruct_target,project_native_point
from wows_autopilot.coarse_aim_points import ShipDimensions,world_anchors,PARTS
from wows_autopilot.cadenced_aim import CadencedAim
from wows_autopilot.weapon_ui import decode_main_ui
from wows_autopilot.windows_input import WindowBinding,Win32Backend,BoundedInput
from tools.run_moving_aim_lab import read,publish_projection_request,SOURCE


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--seconds',type=int,default=20);parser.add_argument('--run-name',default='projection-reference')
    parser.add_argument('--aim-parts',action='store_true',help='Explicit bounded camera execution over five current body anchors; no lead or firing')
    parser.add_argument('--target-ui-id',type=int)
    parser.add_argument('--target-ship',choices=('PGSB210_Schlieffen','PJSB018_Yamato_1944'),default='PGSB210_Schlieffen')
    parser.add_argument('--parts',nargs='+',choices=PARTS)
    args=parser.parse_args()
    if args.target_ui_id is not None and args.target_ui_id<=0:raise ValueError('positive target UI identity required')
    parts=tuple(args.parts or PARTS)
    if not 10<=args.seconds<=40 or not args.run_name or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in args.run_name):
        raise ValueError('bounded duration and safe run name required')
    plan=read(ROOT/'output/fire-control-live-trial-plan.json')
    if not plan.get('projection_reference_authorized') or plan.get('manual_restart_pending'):raise ValueError('explicit current projection-reference trial required')
    if args.aim_parts and (not plan.get('projection_camera_validation_authorized') or not plan.get('camera_inputs_authorized') or args.seconds!=40):
        raise ValueError('explicit forty-second camera part trial required')
    identity=plan['capture_id'];folder=ROOT/'evidence/telemetry/trials'/identity;path=folder/(args.run_name+'.jsonl')
    builder=WorldBuilder();exchange=ProjectionExchange(identity);world=None;frame=None;last=None;anchor_wall=anchor_game=None
    start=time.monotonic();target_id=None;counts=Counter();failure=None;timings=[];packets=0;mouse_records=[]
    io=BoundedInput(Win32Backend(WindowBinding(**read(ROOT/'evidence/live-window.json')))) if args.aim_parts else None
    cadence=CadencedAim(.8);part_index=0;part_started=None;part_results=[];part_errors=[]
    schema=read(ROOT/'assets/ui/13699633/weapon-ui-schema.json')
    ship=read(ROOT/'assets/parameters/13699633'/(args.target_ship+'.json'));hull=ship['raw_ship']['A_Hull']
    dimensions=ShipDimensions(hull['size'][0],hull['deckHeight'],parameter_id=ship['parameter_id'])
    with path.open('x',encoding='utf-8') as log:
        try:
            while time.monotonic()-start<args.seconds:
                if (SOURCE/'pause.json').exists():raise ValueError('capture stopped')
                if io:
                    io.check()
                    if io.backend.user.GetAsyncKeyState(0x1B)&0x8000:raise ValueError('Escape stop requested')
                    delta=cadence.step(time.monotonic())
                    if delta:
                        io.aim_step(*delta);sent_at=time.monotonic();cadence.committed(delta,sent_at);packets+=1
                        mouse_records.append({'elapsed_wall_s':sent_at-start,'delta':delta,'part':parts[part_index]})
                candidate=read(SOURCE/'snapshot.json')
                if not candidate or (candidate.get('probe_sampling',{}).get('capture_limits') or {}).get('id')!=identity:
                    time.sleep(.01);continue
                key=(candidate['session'],candidate['battle_serial'],candidate['sequence'])
                if key!=last:
                    frame=candidate;world=builder.build(frame);last=key;anchor_wall=time.monotonic();anchor_game=world.game_clock+world.age_seconds
                    info=component_rows(frame,'battleInfo')[0]
                    if info.get('battleType')!='TrainingBattle' or info.get('isReplayPlaying') is not False:raise ValueError('live training required')
                now=anchor_game+time.monotonic()-anchor_wall
                if now-world.game_clock>1:raise ValueError('UI observation stale')
                own=next(s for s in world.ships if s.own);targets=[s for s in world.ships if not s.own and s.alive and s.team_id!=own.team_id
                    and (args.target_ui_id is None or s.entity_id==args.target_ui_id)]
                if len(targets)!=1:raise ValueError('single visible training target required')
                target=targets[0]
                if target_id is None:target_id=target.entity_id
                if target.entity_id!=target_id:raise ValueError('target changed')
                if io and (target.parameter_id!=ship['parameter_id'] or world.speed_knots is None or abs(world.speed_knots)>.05 or
                           world.telegraph!=0 or decode_main_ui(frame,schema).get('main_lock_candidate_ids')!=[target_id]):
                    raise ValueError('stopped own ship and matching selected ship lock required')
                if target.metric_xz_km is None or world.native_unit_km is None:time.sleep(.01);continue
                if exchange.pending is not None:
                    reply=exchange.accept(read(SOURCE/'projection-snapshot.json') or {},now)
                    if reply:
                        begin=time.perf_counter();row={'frame':world.sequence,'world_game_clock':world.game_clock,
                            'projected_at_game_clock':reply['projected_at_game_clock'],'projection':reply['projection'],
                            'map_position_native':[target.metric_xz_km[0]/world.native_unit_km,0.,target.metric_xz_km[1]/world.native_unit_km]}
                        try:
                            row['reconstruction']=reconstruct_target(reply['projection']);row['state']='reconstructed'
                        except (ValueError,KeyError) as error:row.update(state='rejected',reason=str(error))
                        elapsed=time.perf_counter()-begin;timings.append(elapsed);row['solver_seconds']=elapsed
                        if io and row['state']=='reconstructed':
                            measurement=row['reconstruction'];part=parts[part_index]
                            if part_started is None:part_started=now
                            point=world_anchors(dimensions,measurement['position_native'],
                                reply['projection']['target_reference']['map_position']['yaw'],1/15)[part]
                            pixel=project_native_point(measurement,point,now);error=[pixel[i]-measurement['principal_ui_pixels'][i] for i in (0,1)]
                            mono=time.monotonic();age=now-measurement['observed_game_clock']
                            row['aim']={'part':part,'point_native':point,'screen_ui_pixels':pixel,'error_ui_pixels':hypot(*error),
                                'cadence':cadence.observe((target_id,part),reply['projection_tick'],error,mono-age,mono),
                                'controller_state':cadence.state,'mouse_packets_total':packets,'part_elapsed_s':now-part_started}
                            part_errors.append((now-part_started,hypot(*error)))
                        counts[row['state']]+=1;log.write(json.dumps(row)+'\n');log.flush()
                        if io and row['state']!='reconstructed':raise ValueError('camera measurement rejected: '+row['reason'])
                        if io and now-part_started>=6 and cadence.state!='moving':
                            settled=[e for t,e in part_errors if t>=2]
                            part_results.append({'part':parts[part_index],'samples_after_two_seconds':len(settled),
                                'within_4_ui_pixels':sum(e<=4 for e in settled),'maximum_error_after_two_seconds':max(settled) if settled else None})
                            cadence.halt();part_index+=1;part_started=None;part_errors=[]
                            if part_index==len(parts):break
                if exchange.pending is None:
                    center=(target.metric_xz_km[0]/world.native_unit_km,0.,target.metric_xz_km[1]/world.native_unit_km)
                    span=min(20.,max(2.,(target.distance_km or 6)/world.native_unit_km/10))
                    decision={'target_id':target_id,'source_frame':world.sequence,'points':calibration_points(center,span),
                              'include_target_reference':True,'issued_at_game_clock':now}
                    request=exchange.request(world,decision,now)
                    if request:publish_projection_request(request)
                time.sleep(.004)
        except Exception as error:failure=str(error)
        finally:
            cadence.halt()
            if io:io.release_all()
    report={'capture_id':identity,'failure':failure,'target_id':target_id,'counts':dict(counts),
        'maximum_solver_seconds':max(timings) if timings else None,'source':str(path),
        'native_inputs_sent':packets,'parts':part_results,'finished_all_parts':part_index==len(parts) if io else None,
        'decision_interval_s':.8 if io else None,'firing_or_navigation_inputs':0,
        'geometry_source_sha256':hashlib.sha256((ROOT/'wows_autopilot/projection_geometry.py').read_bytes()).hexdigest(),
        'actual_position_accuracy_verified':False}
    (folder/(args.run_name+'-summary.json')).write_text(json.dumps(report,indent=2))
    if io:(folder/(args.run_name+'-mouse.json')).write_text(json.dumps(mouse_records))
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
