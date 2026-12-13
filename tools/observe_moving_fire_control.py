"""Bounded live inference observer; never imports or sends native inputs."""
import argparse,json,sys,time
from collections import Counter
from pathlib import Path
from dataclasses import replace
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder,component_rows
from wows_autopilot.enemy_motion_history import EnemyMotionHistory
from wows_autopilot.enemy_motion_inference import MotionProfileHypothesis
from wows_autopilot.motion_inference_worker import MotionInferenceWorker
from wows_autopilot.forecast_revalidation import revalidate_forecast
from wows_autopilot.control_rollout import MotionParameters
from wows_autopilot.propulsion import PropulsionParameters
from wows_autopilot.coarse_aim_points import ShipDimensions
from wows_autopilot.main_fire_control import MainFireControl
from wows_autopilot.aim_feedback import FeedbackConfig
from wows_autopilot.weapon_orders import WeaponOrder
from wows_autopilot.main_lock_decoder import load_reviewed_main_lock
from wows_autopilot.ranging_semantics import load_reviewed_ranging
SOURCE=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe')


def read(path):
    try:return json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError):return None


def profiles_for_schlieffen():
    ship=read(ROOT/'assets/parameters/13699633/PGSB210_Schlieffen.json')
    profile=read(ROOT/'output/live-motion-profile.json')
    if ship['parameter_id']!=profile['ship_parameter_id']:raise ValueError('steering profile belongs to another ship')
    steering=MotionParameters(**profile['parameters'])
    modernization=next(e['modifiers'] for e in profile['resolved_equipment'] if e['name']=='PCM024_Engine_Mod_II')
    profiles=[]
    for upgraded in (False,True):
        for signal in (False,True):
            modifiers=dict(modernization) if upgraded else {}
            if signal:modifiers['speedCoef']=1.05
            propulsion=PropulsionParameters.from_components(ship['raw_ship']['A_Hull'],ship['raw_ship']['A_Engine'],modifiers)
            profiles.append(MotionProfileHypothesis(f'engine{int(upgraded)}_speed{int(signal)}',ship['parameter_id'],
                replace(steering,propulsion=propulsion),
                'current target GameParams; engine modernization/speed signal hypothesized, same-ship empirical steering'))
    dims=ShipDimensions(ship['raw_ship']['A_Hull']['size'][0],ship['raw_ship']['A_Hull']['deckHeight'],
        source='current GameParams coarse body reference',parameter_id=ship['parameter_id'])
    return ship,profiles,dims


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--seconds',type=int,default=130);parser.add_argument('--run-name',default='moving-inference-observer')
    args=parser.parse_args()
    if not 20<=args.seconds<=180 or not args.run_name or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in args.run_name):
        raise ValueError('bounded observation duration and run name required')
    plan=read(ROOT/'output/fire-control-live-trial-plan.json');identity=plan['capture_id']
    if plan.get('experiment')!='moving_target_anchors' or plan.get('manual_restart_pending'):raise ValueError('current moving training capture required')
    folder=ROOT/'evidence/telemetry/trials'/identity;folder.mkdir(exist_ok=True)
    path=folder/(args.run_name+'.jsonl')
    if path.exists():raise ValueError('observer run already exists')
    ship,profiles,dims=profiles_for_schlieffen();builder=WorldBuilder();history=EnemyMotionHistory(window_seconds=4.)
    decoder=load_reviewed_main_lock(ROOT)
    control=MainFireControl(FeedbackConfig(10,2,1,.4,.1,height_tolerance_native=.05),load_reviewed_ranging(ROOT))
    last=None;world=None;target_id=None;result=None;job_id=0;active=None;frame_count=0;jobs=[];states=Counter();failure=None;last_offer=-1
    with MotionInferenceWorker() as worker,path.open('x',encoding='utf-8') as log:
        def emit(row):log.write(json.dumps(row)+'\n');log.flush()
        wait_deadline=time.monotonic()+600
        try:
            while time.monotonic()<wait_deadline:
                if active is not None and time.monotonic()-active>=args.seconds:break
                if (SOURCE/'pause.json').exists():raise ValueError('probe paused')
                completed=worker.poll()
                if completed and completed['kind']=='forecast':
                    result=completed
                    item=dict(kind='worker_result',job_id=result['job_id'],worker_seconds=result['worker_seconds'],
                        source_frame=result['inference']['source_frame'],candidate_count=result['inference']['candidate_count'],
                        compatible_count=len(result['inference']['compatible_hypotheses']),forecast_state=result['forecast']['state'])
                    jobs.append(item);emit(item);print(json.dumps(item),flush=True)
                frame=read(SOURCE/'snapshot.json')
                if not frame or (frame.get('probe_sampling',{}).get('capture_limits') or {}).get('id')!=identity:
                    time.sleep(.01);continue
                key=(frame['session'],frame['battle_serial'],frame['sequence'])
                if key==last:time.sleep(.01);continue
                world=builder.build(frame);last=key;frame_count+=1
                if active is None:active=time.monotonic()
                info=component_rows(frame,'battleInfo')[0];own=frame['own_ship']
                if info.get('battleType')!='TrainingBattle' or info.get('isReplayPlaying') is not False:
                    raise ValueError('live training required')
                enemies=[s for s in world.ships if not s.own and s.alive and s.team_id!=own['teamId']]
                if len(enemies)!=1 or enemies[0].parameter_id!=ship['parameter_id']:raise ValueError('one configured Schlieffen target required')
                target=enemies[0]
                if target_id is None:target_id=target.entity_id
                if target_id!=target.entity_id:raise ValueError('target changed')
                history.update(world,target_id)
                arguments=history.inference_arguments(world,target_id,profiles)
                if arguments and worker.ready and worker.future is None and world.sequence!=last_offer:
                    job_id+=1
                    if worker.offer(dict(job_id=job_id,world=world,inference=arguments,dimensions=dims,aim_part='upper_belt',horizon_s=20)):
                        last_offer=world.sequence
                row=dict(kind='observation',frame=world.sequence,game_clock=world.game_clock,target_id=target_id,state='warming_history')
                if result:
                    observations=[o for o in history.observations(world,target_id) if o['game_clock']>=result['inference']['observed_at']]
                    checked=revalidate_forecast(world,result,observations,speed_source='position_window_difference',max_age_s=4.)
                    row.update(state=checked['state'],lag_seconds=checked['lag_seconds'],retained_count=len(checked['predictions']))
                    if checked['predictions']:
                        predictions=checked['predictions'];ref=predictions[0];now=world.game_clock+world.age_seconds
                        ctx=world.source_session+'/'+str(world.battle_serial)
                        order=WeaponOrder('main',target_id,'prepare','read-only moving physics evaluation',ctx,world.sequence,now+2,issued_at=now,
                            ammo_id=own['fire_control']['selected_ammo_ids'].get('main'),aim_height_native=ref.impact_height_native,
                            aim_height_source=dims.source,aim_reference_id=ref.impact_reference_id)
                        feedback=control.prepare_candidates(world,frame,order,predictions,max_spread_m=5,
                            lock=decoder.observe(frame),now_game=now,planned_fire_at=now+1.2)
                        row['final_feedback']=feedback
                states[row['state']]+=1;emit(row)
        except Exception as error:failure=str(error)
    report=dict(capture_id=identity,failure=failure,frames=frame_count,jobs=jobs,states=dict(states),
        input_sent=False,weapon_release_authorized=False,live_final_shots_verified=False,source=str(path))
    (folder/(args.run_name+'-summary.json')).write_text(json.dumps(report,indent=2))
    print(json.dumps({k:v for k,v in report.items() if k!='jobs'}),flush=True)


if __name__=='__main__':main()
