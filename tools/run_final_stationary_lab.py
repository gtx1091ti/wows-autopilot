"""Bounded stationary or explicitly selected moving-target final-aim training."""
import argparse,json,sys,time
from pathlib import Path
from math import hypot
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder,component_rows
from wows_autopilot.target_motion import TargetMotionEstimator
from wows_autopilot.coarse_aim_points import ShipDimensions
from wows_autopilot.propulsion import PropulsionParameters,PropulsionState
from wows_autopilot.enemy_propulsion import EnemyPropulsionHypothesis
from wows_autopilot.main_fire_control import MainFireControl,propulsion_predictions
from wows_autopilot.aim_feedback import FeedbackConfig
from wows_autopilot.weapon_orders import WeaponOrder
from wows_autopilot.shot_aim_event import ShotAimDispatcher,ShotAimEvent
from wows_autopilot.main_lock_decoder import load_reviewed_main_lock
from wows_autopilot.ranging_semantics import load_reviewed_ranging
from wows_autopilot.weapon_ui import decode_main_ui
from wows_autopilot.moving_aim_request import ProjectionExchange
from wows_autopilot.camera_trajectory import CameraTrajectory
from wows_autopilot.camera_gain import gain_after_stroke
from wows_autopilot.projection_pair import compare_projection_pair
from wows_autopilot.locked_aim_reference import LockedAimReference
from wows_autopilot.windows_input import WindowBinding,Win32Backend,BoundedInput
from tools.run_moving_aim_lab import publish_projection_request,read,SOURCE
from wows_autopilot.enemy_motion_history import EnemyMotionHistory
from wows_autopilot.longitudinal_evidence import assess_longitudinal_change
from wows_autopilot.motion_inference_worker import MotionInferenceWorker
from wows_autopilot.forecast_revalidation import revalidate_forecast
from wows_autopilot.final_motion_estimate import choose_final_estimate
from tools.observe_moving_fire_control import profiles_for_schlieffen
from wows_autopilot.fire_budget import requested_clicks,reserved_clicks

def reserve_training_shot(path,record,maximum=4,*,maximum_clicks=None):
    if type(maximum) is not int or not 1<=maximum<=4:raise ValueError('invalid capture shot budget')
    ledger=read(path) if path.exists() else {'reservations':[]}
    if not isinstance(ledger,dict) or not isinstance(ledger.get('reservations'),list):raise ValueError('invalid shot ledger')
    if len(ledger['reservations'])>=maximum:raise ValueError('capture shot budget exhausted')
    maximum_clicks=maximum if maximum_clicks is None else maximum_clicks
    if type(maximum_clicks) is not int or not 1<=maximum_clicks<=8:raise ValueError('invalid physical click budget')
    clicks=requested_clicks(record)
    if reserved_clicks(ledger)+clicks>maximum_clicks:raise ValueError('capture physical click budget exhausted')
    ledger['reservations'].append({**record,'requested_clicks':clicks,'fire_mode':record.get('fire_mode','single')})
    temp=path.with_suffix('.tmp');temp.write_text(json.dumps(ledger,indent=2));temp.replace(path)

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--execute',action='store_true');parser.add_argument('--shots',type=int,default=0)
    parser.add_argument('--run-name',default='final-stationary');parser.add_argument('--moving',action='store_true');args=parser.parse_args()
    if not args.execute or not 0<=args.shots<=4:raise ValueError('explicit execution and at most four training clicks required')
    if not args.run_name or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in args.run_name):raise ValueError('invalid run name')
    plan=read(ROOT/'output/fire-control-live-trial-plan.json');identity=plan['capture_id']
    if plan.get('live_tests_paused_by_user'):raise ValueError('live tests paused by user; offline only')
    room_confirmed=(plan.get('final_moving_validation') and plan.get('moving_target_confirmed') and plan.get('nominal_estimate_experiment')) if args.moving else (plan.get('final_stationary_validation') and plan.get('static_target_confirmed'))
    if (not room_confirmed or
        not plan.get('secondary_disabled_confirmed') or not plan.get('camera_inputs_authorized') or plan.get('manual_restart_pending')):
        raise ValueError('configured room, weapon isolation and current client load must be confirmed')
    if args.shots and not plan.get('firing_allowed'):raise ValueError('this trial does not authorize firing')
    folder=ROOT/'evidence/telemetry/trials'/identity;path=folder/(args.run_name+'.jsonl')
    budget_path=folder/'main-shot-budget.json';budget=read(budget_path) if budget_path.exists() else {'reservations':[]}
    maximum_shots=plan.get('max_main_fire_clicks',0)
    if args.shots and (not isinstance(budget,dict) or args.shots+len(budget.get('reservations',[]))>maximum_shots):
        raise ValueError('requested shots exceed the remaining original capture budget')
    if path.exists():raise ValueError('run already exists')
    ship=read(ROOT/'assets/parameters/13699633'/('PGSB210_Schlieffen.json' if args.moving else 'PJSB018_Yamato_1944.json'));raw=ship['raw_ship']
    dims=ShipDimensions(raw['A_Hull']['size'][0],raw['A_Hull']['deckHeight'],source='current GameParams coarse model',parameter_id=ship['parameter_id'])
    parameters=PropulsionParameters.from_components(raw['A_Hull'],raw['A_Engine'])
    schema=read(ROOT/'assets/ui/13699633/weapon-ui-schema.json');decoder=load_reviewed_main_lock(ROOT)
    control=MainFireControl(FeedbackConfig(10,2,1,.4,.1,height_tolerance_native=.05),load_reviewed_ranging(ROOT))
    dispatcher=ShotAimDispatcher();exchange=ProjectionExchange(identity);trajectory=CameraTrajectory()
    io=BoundedInput(Win32Backend(WindowBinding(**read(ROOT/'evidence/live-window.json'))))
    builder=WorldBuilder();estimator=TargetMotionEstimator(stable_constant_velocity=True,scoring_horizon=6)
    frame=world=estimate=target=ui=None;context=None;last=None;anchor_wall=anchor_game=None;target_id=None
    deadline=time.monotonic()+230;event_sequence=0;packets=0;shot_records=[];failure=None;aim_checks=[];last_check=None
    history=EnemyMotionHistory(window_seconds=6.);evidence={};physical_result=None;last_offer=-1;worker=None;profiles=()
    if args.moving:
        _,profiles,_=profiles_for_schlieffen();worker=MotionInferenceWorker();worker.start()

    with path.open('x',encoding='utf-8') as log:
        def emit(row):log.write(json.dumps(row)+'\n');log.flush()
        def tick():
            nonlocal frame,world,estimate,target,ui,context,last,anchor_wall,anchor_game,target_id,deadline,packets,evidence,physical_result,last_offer
            mono=time.monotonic()
            if mono>=deadline:raise ValueError('final-aim lab deadline reached')
            if (SOURCE/'pause.json').exists():raise ValueError('probe stopped')
            if io.backend.user.GetAsyncKeyState(0x1B)&0x8000:raise ValueError('Escape stop requested')
            io.check();candidate=read(SOURCE/'snapshot.json')
            if candidate and (candidate.get('probe_sampling',{}).get('capture_limits') or {}).get('id')==identity:
                key=(candidate['session'],candidate['battle_serial'],candidate['sequence'])
                if key!=last:
                    frame=candidate;world=builder.build(frame);last=key;anchor_wall=time.monotonic();anchor_game=world.game_clock+world.age_seconds
                    if context is None:
                        context=key[:2];deadline=min(deadline,mono+max(0,280-frame['probe_sampling']['capture_elapsed_wall_seconds']))
                    if key[:2]!=context:raise ValueError('battle changed')
                    info=component_rows(frame,'battleInfo')[0];own=frame['own_ship'];camera=component_rows(frame,'camera')[0]
                    if (info.get('battleType')!='TrainingBattle' or info.get('scenario')!='ST_Test' or info.get('isReplayPlaying') is not False or
                        str(frame['game_version']).split(',')[-1]!='13699633' or own['parameter_binding']['parameter_id']!=4074714928):
                        raise ValueError('requires current Schlieffen armor-test training')
                    if world.speed_knots is None or abs(world.speed_knots)>.05 or world.telegraph!=0:raise ValueError('own ship must remain stopped')
                    if camera.get('isBinocular') is not True or camera.get('isAnimating') or camera.get('isTactical') or camera.get('observing'):
                        raise ValueError('acquire the target in binoculars before final testing')
                    enemies=[s for s in world.ships if not s.own and s.alive and s.team_id!=own['teamId']]
                    if len(enemies)!=1 or enemies[0].parameter_id!=ship['parameter_id']:raise ValueError('requires the one configured target ship')
                    target=enemies[0]
                    if target_id is None:target_id=target.entity_id
                    if target.entity_id!=target_id or target.hp is None:raise ValueError('target changed or health unavailable')
                    estimates=estimator.update(world);estimate=estimates.get(target_id)
                    if not args.moving and estimate and (hypot(*estimate.velocity_for())>.002 or abs(estimate.turn_rate_rad_s or 0)>.001):
                        raise ValueError('configured stationary target is moving')
                    if args.moving:
                        history.update(world,target_id);observations=history.observations(world,target_id)
                        evidence=assess_longitudinal_change(observations) if observations else {}
                        arguments=history.inference_arguments(world,target_id,profiles)
                        if (evidence.get('acceleration_supported') and arguments and worker.ready and worker.future is None and world.sequence!=last_offer):
                            if worker.offer(dict(job_id=world.sequence,world=world,inference=arguments,dimensions=dims,
                                aim_part='upper_belt',horizon_s=20,forecast_policy='nominal_experiment')):last_offer=world.sequence
                    ui=decode_main_ui(frame,schema)
                    if decoder.observe(frame) is None:raise ValueError('reviewed lock observation unavailable')
                    if own['fire_control']['selected_ammo_ids'].get('main')!=4171219760:raise ValueError('requires the reviewed AP ammunition')
                    emit({'kind':'state','frame':world.sequence,'game_clock':world.game_clock,'hp':target.hp,
                        'motion_evidence':evidence if args.moving else None,
                        'ready_guns':ui['ready_ui_gun_ids'],'ready_and_aimed':ui['ui_ready_and_aimed_gun_ids']})
            if worker:
                completed=worker.poll()
                if completed and completed['kind']=='forecast':
                    physical_result=completed
                    emit({'kind':'physics_result','source_frame':completed['inference']['source_frame'],
                          'worker_seconds':completed['worker_seconds'],'selection':completed['forecast'].get('selection')})
            if world is None:return None
            now=anchor_game+time.monotonic()-anchor_wall
            if now-world.game_clock>1:raise ValueError('telemetry stale')
            delta=trajectory.step(time.monotonic())
            if delta:
                io.aim_step(*delta);trajectory.committed(delta,time.monotonic());packets+=1
                emit({'kind':'mouse','game_clock':now,'delta':delta})
            return now

        def monitor(held):
            now=tick()
            if now is None:raise ValueError('no current frame')
            hoop=dict(frame['own_ship']['fire_control']['hoop']['hitPos'])
            lock=decoder.observe(frame)
            decision=held.projection(world,estimate,now,locked_target_id=lock.target_id if lock else None,
                sampled_hoop_native=tuple(hoop[a] for a in ('x','y','z')))
            request=exchange.request(world,decision,now)
            if request is None:raise ValueError('unexpected pending projection')
            publish_projection_request(request);until=time.monotonic()+.4
            while time.monotonic()<until:
                now=tick();packet=read(SOURCE/'projection-snapshot.json')
                reply=exchange.accept(packet or {},now)
                if reply:
                    current_hoop=frame['own_ship']['fire_control']['hoop']['hitPos'];lock=decoder.observe(frame)
                    current=held.projection(world,estimate,now,locked_target_id=lock.target_id if lock else None,
                        sampled_hoop_native=tuple(current_hoop[a] for a in ('x','y','z')))
                    pair=compare_projection_pair(reply['projection'],'upper_belt',
                        dict(zip(('x','y','z'),decision['sampled_hoop_offset_native_ship'])),
                        dict(zip(('x','y','z'),current['sampled_hoop_offset_native_ship'])))
                    pair['hoop_drift_coordinate_frame']='locked_target_ship_native'
                    stage=component_rows(frame,'stage')[0]
                    xy=pair.get('anchor_screen_xy')
                    if xy is None:raise ValueError('part projection unavailable')
                    error=(xy[0]-stage['width']/2,xy[1]-stage['height']/2)
                    emit({'kind':'projection_check','frame':world.sequence,'game_clock':now,'error_ui_pixels':error,
                          'pair':pair,'held_decision_issued_at':held.issued_at})
                    return now,error,pair,reply['projection_tick']
                time.sleep(.004)
            exchange.pending=None;raise ValueError('projection response expired')

        def final_decision(now,fire_delay=1.2):
            nonlocal event_sequence
            # A second preparation in the same telemetry frame is correctly
            # ignored by the feedback core. Wait for new evidence instead of
            # relabeling the old frame or interpreting that guard as geometry.
            while control.feedback.last_frame==world.sequence:
                now=tick();time.sleep(.004)
            selected=None
            if args.moving:
                until=time.monotonic()+20;reported_frame=None
                while True:
                    predictions=();selection=None
                    if physical_result:
                        observations=[o for o in history.observations(world,target_id) if o['game_clock']>=physical_result['inference']['observed_at']]
                        checked=revalidate_forecast(world,physical_result,observations,speed_source='position_window_difference',max_age_s=4.)
                        predictions=checked['predictions'];selection=physical_result['forecast'].get('selection')
                    selected=choose_final_estimate(world,estimate,dims,'upper_belt',evidence,
                        physical_predictions=predictions,physical_selection=selection)
                    if selected['prediction'] is not None:
                        predictions=(selected['prediction'],);break
                    if reported_frame!=world.sequence:
                        emit({'kind':'waiting_for_final_model','frame':world.sequence,'state':selected['state']});reported_frame=world.sequence
                    if time.monotonic()>until:raise ValueError('final motion model unavailable: '+selected['state'])
                    now=tick();time.sleep(.004)
            else:
                ctx=world.source_session+'/'+str(world.battle_serial)
                h=EnemyPropulsionHypothesis('configured_stationary',ctx,world.sequence,target_id,parameters,PropulsionState(),0,
                    estimate.heading_radians,0,'Yamato current GameParams','training movement disabled, confirmed by position history',ship['parameter_id'])
                predictions=propulsion_predictions(world,target_id,[h],dimensions=dims,aim_part='upper_belt')
            event_sequence+=1;fire_at=now+fire_delay;ctx=world.source_session+'/'+str(world.battle_serial)
            ref=predictions[0];ammo=frame['own_ship']['fire_control']['selected_ammo_ids']['main']
            order=WeaponOrder('main',target_id,'prepare','bounded final-aim training',ctx,world.sequence,now+2,issued_at=now,ammo_id=ammo,
                aim_height_native=ref.impact_height_native,aim_height_source=dims.source,aim_reference_id=ref.impact_reference_id)
            lock=decoder.observe(frame)
            if args.moving:
                feedback=control.prepare_estimate(world,frame,order,ref,selected['selection'],lock=lock,now_game=now,planned_fire_at=fire_at)
            else:feedback=control.prepare_candidates(world,frame,order,predictions,max_spread_m=5,lock=lock,now_game=now,planned_fire_at=fire_at)
            event=ShotAimEvent(context,event_sequence,target_id,'upper_belt',fire_at,'final_shot_check')
            dispatch=dispatcher.prepare(event,world,estimate,dims,now,locked_target_id=lock.target_id if lock else None,
                flight_time=component_rows(frame,'aimAssist')[0]['collisionTime'],flight_time_source_frame=world.sequence,final_feedback=feedback,
                allow_nominal_final=args.moving)
            if dispatch['camera_command'] is None:raise ValueError('final preparation unavailable: '+dispatch['state']+' / '+feedback['state'])
            dispatch['camera_command']['decision']['observed_motion_at_preparation']={
                'velocity_km_s':estimate.velocity_for(),'turn_rate_rad_s':estimate.turn_rate_rad_s or 0.,
                'acceleration_supported':bool(evidence.get('acceleration_supported'))}
            emit({'kind':'final_plan','frame':world.sequence,'feedback':feedback,'command':dispatch['camera_command']})
            return dispatch['camera_command']['decision']

        try:
            warmup=time.monotonic()+(15 if args.moving else 4)
            while estimate is None or estimate.fit_span_seconds<2 or (args.moving and evidence.get('source_frame')!=world.sequence):
                tick()
                if time.monotonic()>warmup:raise ValueError('motion history unavailable')
                time.sleep(.01)
            for number in range(max(1,args.shots)):
                ready_until=time.monotonic()+45
                while not ui['ui_ready_and_aimed_gun_ids']:
                    tick();time.sleep(.01)
                    if time.monotonic()>ready_until:raise ValueError('no ready aligned main turret')
                aligned=False
                for attempt in range(4):
                    decision=final_decision(tick());held=LockedAimReference.from_decision(world,decision,'upper_belt')
                    now,error,pair,seq=monitor(held)
                    before_error=error;sent_counts=(0,0)
                    if hypot(*error)>4:
                        key=(number,attempt);trajectory.observe(key,seq,error,time.monotonic(),time.monotonic(),calibrate=False)
                        until=time.monotonic()+4
                        while time.monotonic()<until:
                            now,error,pair,seq=monitor(held)
                            trajectory.observe(key,seq,error,time.monotonic(),time.monotonic(),calibrate=False)
                            if trajectory.finished(time.monotonic()):break
                        sent_counts=tuple(trajectory.sent);trajectory.halt()
                    now,error,pair,seq=monitor(held)
                    if any(sent_counts):
                        previous_scale=trajectory.scale
                        trajectory.scale,observed_gain=gain_after_stroke(previous_scale,before_error,error,sent_counts)
                        emit({'kind':'completed_stroke_gain','frame':world.sequence,'before_error':before_error,'after_error':error,
                            'sent_counts':sent_counts,'previous_scale':previous_scale,'observed_gain':observed_gain,'next_scale':trajectory.scale})
                    if hypot(*error)<=4 and pair.get('same_screen_ray_within_tolerance'):
                        aligned=True;break
                if not aligned:raise ValueError('finite final placement did not align')
                # Freeze a fresh final plan with sufficient time to recheck T(r).
                decision=final_decision(tick(),fire_delay=.7 if args.moving else 1.2);held=LockedAimReference.from_decision(world,decision,'upper_belt');fire_at=decision['planned_fire_at_game_clock']
                now,error,pair,seq=monitor(held);final_key=('final',number);final_stroke=False
                # A fresh final prediction may differ from the preparation
                # point. Execute that one last complete correction explicitly;
                # do not freeze a new point and merely hope the old aim fits.
                if hypot(*error)>2:
                    trajectory.observe(final_key,seq,error,time.monotonic(),time.monotonic(),calibrate=False)
                    if trajectory.duration+.2>fire_at-now:raise ValueError('final correction needs a later release time')
                    final_stroke=True
                while True:
                    now,error,pair,seq=monitor(held)
                    if final_stroke:trajectory.observe(final_key,seq,error,time.monotonic(),time.monotonic(),calibrate=False)
                    last_check={'frame':world.sequence,'game_clock':now,'error_ui_pixels':hypot(*error),'pair':pair}
                    if now>=fire_at:break
                if final_stroke and not trajectory.finished(time.monotonic()):raise ValueError('final correction incomplete')
                trajectory.halt()
                prepared=decision['observed_motion_at_preparation'];velocity=estimate.velocity_for()
                velocity_change=hypot(*(velocity[i]-prepared['velocity_km_s'][i] for i in (0,1)))
                turn_change=abs((estimate.turn_rate_rad_s or 0)-prepared['turn_rate_rad_s'])
                flight_change=abs(component_rows(frame,'aimAssist')[0]['collisionTime']-decision['flight_time_game_seconds'])
                emit({'kind':'scheduled_release_check',**last_check,'lateness_seconds':now-fire_at,
                    'flight_time_change_s':flight_change,'velocity_change_km_s':velocity_change,'turn_rate_change_rad_s':turn_change})
                if args.moving and (velocity_change>.005 or turn_change>.005 or
                    (not prepared['acceleration_supported'] and evidence.get('acceleration_supported'))):
                    raise ValueError('motion changed after final preparation')
                if flight_change>.15:
                    raise ValueError('flight time changed after final preparation')
                if now-fire_at>.2 or hypot(*error)>4 or not pair.get('same_screen_ray_within_tolerance') or not ui['ui_ready_and_aimed_gun_ids']:
                    raise ValueError('scheduled final check failed')
                aim_checks.append(last_check);emit({'kind':'final_check',**last_check})
                if args.shots==0:break
                before_hp=target.hp;before_ready=set(ui['ready_ui_gun_ids']);flight=component_rows(frame,'aimAssist')[0]['collisionTime']
                shot={'number':number+1,'planned_fire_at':fire_at,'input_game_clock':now,'source_frame':world.sequence,
                    'hp_before':before_hp,'minimum_hp_after':before_hp,'flight_time_s':flight,'ready_and_aimed_guns':ui['ui_ready_and_aimed_gun_ids'],
                    'reload_transition_observed':False,'final_check':last_check,'input_inserted':False}
                shot_records.append(shot)
                # Reserve before native input, so a crash or uncertain insertion
                # cannot make a retry silently exceed this capture's shot cap.
                reserve_training_shot(budget_path,{'run':args.run_name,'shot':number+1,'source_frame':world.sequence,
                    'planned_fire_at':fire_at,'reservation_before_input':True},maximum_shots)
                emit({'kind':'shot_reserved',**shot});io.click();shot['input_inserted']=True;emit({'kind':'shot_input',**shot})
                until=now+flight+3
                while tick()<until:
                    shot['minimum_hp_after']=min(shot['minimum_hp_after'],target.hp)
                    if before_ready-set(ui['ready_ui_gun_ids']):shot['reload_transition_observed']=True
                    time.sleep(.01)
                shot['observed_hp_loss']=before_hp-shot['minimum_hp_after'];emit({'kind':'shot_outcome',**shot})
                print(json.dumps({'shot':number+1,'hp_loss':shot['observed_hp_loss'],'reload_transition':shot['reload_transition_observed']}),flush=True)
        except Exception as error:failure=str(error)
        finally:
            trajectory.halt();io.release_all()
            if worker:worker.close()
    report={'capture_id':identity,'failure':failure,'aim_checks':aim_checks,'shots':shot_records,'mouse_packets':packets,
        'moving_target':args.moving,'nominal_estimate_experiment':args.moving,
        'target_id':target_id,'navigation_inputs':0,'other_weapon_inputs':0,'physical_user_input_monitored':False,
        'damage_after_main_input_observed':any(s.get('observed_hp_loss',0)>0 and s['reload_transition_observed'] for s in shot_records),
        'all_requested_checks_finished':failure is None and len(aim_checks)==max(1,args.shots),'source':str(path)}
    (folder/(args.run_name+'-summary.json')).write_text(json.dumps(report,indent=2))
    if args.shots and report['all_requested_checks_finished']:
        (SOURCE/'pause.json').write_text(json.dumps({'state':'paused','reason':'final_stationary_lab_finished','resume_requires_user_confirmation':True}))
    print(json.dumps({k:v for k,v in report.items() if k not in ('shots','aim_checks')}),flush=True)

if __name__=='__main__':main()
