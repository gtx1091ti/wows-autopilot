"""Finite training shots using calibrated structural measurements and local motion."""
import argparse,json,sys,time,hashlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder,component_rows
from wows_autopilot.moving_aim_request import ProjectionExchange
from wows_autopilot.projection_geometry import calibration_points
from wows_autopilot.structured_main_aim import StructuredMainAim,StructuredAimModel
from wows_autopilot.weapon_coordinator import WeaponCoordinator
from wows_autopilot.weapon_orders import Target,Opportunity
from wows_autopilot.coarse_aim_points import ShipDimensions,PARTS
from wows_autopilot.armor_aim_selection import ArmorAimSelector
from wows_autopilot.propulsion import PropulsionParameters
from wows_autopilot.main_weapon_executor import MainWeaponExecutor
from wows_autopilot.weapon_ui import decode_main_ui
from wows_autopilot.main_lock_decoder import load_reviewed_main_lock
from wows_autopilot.ranging_semantics import load_reviewed_ranging
from wows_autopilot.aim_feedback import FeedbackConfig
from wows_autopilot.windows_input import WindowBinding,Win32Backend,BoundedInput
from tools.run_moving_aim_lab import read,publish_projection_request,SOURCE
from tools.run_final_stationary_lab import reserve_training_shot


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--shots',type=int,default=0);parser.add_argument('--seconds',type=int,default=90)
    parser.add_argument('--run-name',default='structured-fire');parser.add_argument('--target-ui-id',type=int)
    parser.add_argument('--target-ship',choices=('PGSB210_Schlieffen','PJSB018_Yamato_1944'),default='PGSB210_Schlieffen')
    parser.add_argument('--minimum-shot-gap',type=float,default=0)
    parser.add_argument('--aim-part-sequence',nargs='+',choices=PARTS,default=['upper_belt']);parser.add_argument('--armor-select',action='store_true');args=parser.parse_args()
    if len(args.aim_part_sequence)>2:raise ValueError('at most two ordered part choices required')
    if args.target_ui_id is not None and args.target_ui_id<=0:raise ValueError('positive target identity required')
    if not 0<=args.minimum_shot_gap<=45:raise ValueError('bounded shot separation required')
    if not 0<=args.shots<=2 or not 20<=args.seconds<=90 or not args.run_name or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in args.run_name):
        raise ValueError('finite training bounds required')
    plan=read(ROOT/'output/fire-control-live-trial-plan.json')
    if plan.get('live_tests_paused_by_user'):raise ValueError('live tests paused by user; offline only')
    if args.armor_select and not plan.get('armor_selection_validation_authorized'):raise ValueError('explicit armor-selection experiment required')
    if (plan.get('manual_restart_pending') or not plan.get('structured_fire_validation_authorized') or
        not plan.get('camera_inputs_authorized') or not plan.get('secondary_disabled_confirmed') or
        (args.shots and (not plan.get('firing_allowed') or plan.get('max_main_fire_clicks')!=2))):
        raise ValueError('current explicit training camera/fire scope required')
    capture=plan['capture_id'];folder=ROOT/'evidence/telemetry/trials'/capture;path=folder/(args.run_name+'.jsonl')
    if path.exists():raise ValueError('existing experiment')
    budget=folder/'main-shot-budget.json';ledger=read(budget) if budget.exists() else {'reservations':[]}
    if args.shots+len(ledger['reservations'])>2:raise ValueError('original capture shot budget exhausted')
    ship=read(ROOT/'assets/parameters/13699633'/(args.target_ship+'.json'));raw=ship['raw_ship']
    dims=ShipDimensions(raw['A_Hull']['size'][0],raw['A_Hull']['deckHeight'],parameter_id=ship['parameter_id'])
    parameters=PropulsionParameters.from_components(raw['A_Hull'],raw['A_Engine'],{'speedCoef':1.05})
    selector=None;last_selection=None;selection_at=-1e9
    if args.armor_select:
        own_parameters=read(ROOT/'assets/parameters/13699633/PGSB210_Schlieffen.json')
        ammo=next(v for v in own_parameters['ammunition'].values() if v['id']==4171219760)
        name='schlieffen' if args.target_ship=='PGSB210_Schlieffen' else 'yamato'
        selector=ArmorAimSelector(read(ROOT/'assets/armor/13699633'/(name+'-hull-armor.json')),dims,ammo)
    schema=read(ROOT/'assets/ui/13699633/weapon-ui-schema.json');decoder=load_reviewed_main_lock(ROOT,allow_multi_target=args.target_ui_id is not None);ranging=load_reviewed_ranging(ROOT)
    core=StructuredMainAim({ship['parameter_id']:StructuredAimModel(dims,parameters.max_forward,selector)})
    coordinator=WeaponCoordinator(FeedbackConfig(10,2,1,1,.2),schema,decoder,ranging,structured_main=core)
    builder=WorldBuilder();exchange=ProjectionExchange(capture)
    executor=MainWeaponExecutor(core,max_shots=args.shots,minimum_shot_gap=args.minimum_shot_gap)
    io=BoundedInput(Win32Backend(WindowBinding(**read(ROOT/'evidence/live-window.json'))))
    start=time.monotonic();last=None;world=frame=None;anchor_game=anchor_wall=None;context=None;target_id=None
    observations=0;failure=None;shots=executor.shots;checks=executor.checks
    with path.open('x',encoding='utf-8') as log:
        def emit(row):log.write(json.dumps(row)+'\n');log.flush()
        def drain():
            for event in executor.drain_events():
                emit(event)
                if event['kind']=='shot_outcome':
                    print(json.dumps({'shot':event['number'],'hp_loss':event['observed_hp_loss'],'reload':event['reload_transition_observed']}),flush=True)
        try:
            while time.monotonic()-start<args.seconds:
                if (SOURCE/'pause.json').exists():raise ValueError('capture stopped')
                io.check()
                if io.backend.user.GetAsyncKeyState(0x1B)&0x8000:raise ValueError('Escape stop requested')
                executor.tick(io);drain()
                candidate=read(SOURCE/'snapshot.json')
                if not candidate or (candidate.get('probe_sampling',{}).get('capture_limits') or {}).get('id')!=capture:
                    time.sleep(.004);continue
                key=(candidate['session'],candidate['battle_serial'],candidate['sequence'])
                if key!=last:
                    frame=candidate;world=builder.build(frame);last=key;anchor_wall=time.monotonic();anchor_game=world.game_clock+world.age_seconds
                    if context is None:context=key[:2]
                    if key[:2]!=context:raise ValueError('battle changed')
                    info=component_rows(frame,'battleInfo')[0];own=next(s for s in world.ships if s.own)
                    targets=[s for s in world.ships if not s.own and s.alive and s.team_id!=own.team_id
                             and (args.target_ui_id is None or s.entity_id==args.target_ui_id)]
                    if (info.get('battleType')!='TrainingBattle' or info.get('scenario')!='ST_Test' or info.get('isReplayPlaying') is not False or
                        str(frame['game_version']).split(',')[-1]!='13699633' or len(targets)!=1 or targets[0].parameter_id!=ship['parameter_id'] or
                        world.speed_knots is None or abs(world.speed_knots)>.05 or world.telegraph!=0):raise ValueError('configured stopped-own-ship training required')
                    target=targets[0]
                    if target_id is None:target_id=target.entity_id
                    lock=decoder.observe(frame);ui=decode_main_ui(frame,schema)
                    if target.entity_id!=target_id or target.hp is None or lock is None or lock.target_id!=target_id:raise ValueError('current matching target lock required')
                    if frame['own_ship']['fire_control']['selected_ammo_ids'].get('main')!=4171219760:raise ValueError('reviewed main AP required')
                now=anchor_game+time.monotonic()-anchor_wall
                executor.observe_frame(world,frame,ui,now);drain()
                if args.shots and len(shots)>=args.shots and executor.active_shot is None:break
                reply=exchange.accept(read(SOURCE/'projection-snapshot.json') or {},now) if exchange.pending else None
                if reply:
                    observations+=1
                    emit({'kind':'projection','at':now,'frame':world.sequence,'reply':reply})
                    frozen_lead=executor.synchronize((*context,target_id),now)
                    requested_part='auto' if selector else args.aim_part_sequence[min(len(shots),len(args.aim_part_sequence)-1)]
                    opportunity=Opportunity('main',target_id,world.sequence,world.source_session+'/'+str(world.battle_serial),
                        now+1,world.game_clock,'selected global training target; shared coordinator preparation',
                        ammo_id=4171219760,mount_ids=tuple(ui['ready_ui_gun_ids']))
                    coordinated=coordinator.prepare(world,frame,
                        [Target(target_id,target.kind,target.distance_km,target.hp/target.max_hp)],
                        [opportunity],main_lock=lock,now_game=now,main_projection_reply=reply,
                        structured_aim_part=requested_part,structured_final_lead=frozen_lead,
                        main_camera_moving=executor.moving)
                    preparation=coordinated['main_preparation']
                    if preparation['state']=='structured_aim_ready' and selector and preparation['armor_selection_at']!=selection_at:
                        selection_at=preparation['armor_selection_at']
                        emit({'kind':'armor_selection','at':now,'target_id':target_id,'selection':preparation['armor_selection']})
                    executor.observe(preparation,world,frame,ui,reply['projection_tick'],now,
                        anchor_game=anchor_game,anchor_monotonic=anchor_wall)
                    drain()
                    if executor.candidate is not None:
                        if not args.shots:break
                        executor.commit(io,lambda shot:reserve_training_shot(budget,
                            {'run':args.run_name,'number':shot['number'],'game_clock':shot['input_game_clock']},2))
                        drain()
                if exchange.pending is None:
                    center=(target.metric_xz_km[0]/world.native_unit_km,0.,target.metric_xz_km[1]/world.native_unit_km)
                    span=min(20.,max(2.,target.distance_km/world.native_unit_km/10))
                    request=exchange.request(world,{'target_id':target_id,'source_frame':world.sequence,'points':calibration_points(center,span),
                        'include_target_reference':True,'issued_at_game_clock':now},now)
                    if request:publish_projection_request(request)
                time.sleep(.004)
            else:failure='bounded experiment duration exhausted'
        except Exception as error:failure=str(error)
        finally:executor.stop();drain();io.release_all()
    report={'capture_id':capture,'failure':failure,'target_id':target_id,'target_parameter_id':ship['parameter_id'],
        'observations':observations,'mouse_packets':executor.packets,'shots':shots,'checks':checks,
        'all_requested_shots_observed':len(shots)==args.shots and all('observed_hp_loss' in s for s in shots) if args.shots else bool(checks),
        'navigation_inputs':0,'other_weapon_inputs':0,'prediction_model':'causal endpoint velocity, constant turn, final net-speed relaxation',
        'armor_based_part_selection':args.armor_select,
        'decision_engine':'WeaponCoordinator/StructuredMainAim','execution_engine':'MainWeaponExecutor',
        'execution_source_sha256':hashlib.sha256((ROOT/'wows_autopilot/main_weapon_executor.py').read_bytes()).hexdigest(),
        'decision_source_sha256':hashlib.sha256((ROOT/'wows_autopilot/structured_main_aim.py').read_bytes()).hexdigest(),
        'source':str(path),'motion_source_sha256':hashlib.sha256((ROOT/'wows_autopilot/structured_target_motion.py').read_bytes()).hexdigest()}
    (folder/(args.run_name+'-summary.json')).write_text(json.dumps(report,indent=2));print(json.dumps(report),flush=True)


if __name__=='__main__':main()
