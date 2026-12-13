"""Bounded combined training host: asynchronous tactics, single fast input owner."""
import argparse,json,sys,time,hashlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.combat_loop import CombatLoop
from wows_autopilot.combat_runtime import CombatRuntime
from wows_autopilot.main_factory import load_main_pipeline
from wows_autopilot.world_state import WorldBuilder,component_rows
from wows_autopilot.control_feedback import ControlFeedback
from wows_autopilot.control_rollout import Controls
from wows_autopilot.windows_input import BoundedInput,Win32Backend,WindowBinding
from tools.run_moving_aim_lab import read,publish_projection_request,SOURCE
from tools.run_final_stationary_lab import reserve_training_shot
from wows_autopilot.training_target_handoff import TrainingTargetHandoff
from wows_autopilot.three_class_training import ThreeClassTrainingCycle
from wows_autopilot.fire_budget import validate_trial_fire_scope,reserved_clicks


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--execute',action='store_true')
    parser.add_argument('--seconds',type=int,default=90);parser.add_argument('--shots',type=int,default=0)
    parser.add_argument('--fire-mode',choices=('single','salvo'),default='single')
    parser.add_argument('--navigation',action='store_true');parser.add_argument('--auxiliary',action='store_true')
    parser.add_argument('--target-handoff',action='store_true')
    parser.add_argument('--three-class-policy',action='store_true')
    parser.add_argument('--skip-destroyer',action='store_true')
    parser.add_argument('--max-distance',type=float,default=16.)
    parser.add_argument('--run-name',default='combined');args=parser.parse_args()
    shot_ceiling=3 if args.three_class_policy and not args.skip_destroyer else 2
    if not args.execute or not 20<=args.seconds<=180 or not 0<=args.shots<=shot_ceiling:raise ValueError('explicit bounded training execution required')
    if not 0<args.max_distance<=16:raise ValueError('this experiment is limited to 16 km')
    if args.three_class_policy and args.target_handoff:raise ValueError('one controlled target schedule required')
    if args.skip_destroyer and not args.three_class_policy:raise ValueError('skip-destroyer requires the class policy schedule')
    if not args.run_name or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in args.run_name):raise ValueError('safe run name required')
    plan=read(ROOT/'output/fire-control-live-trial-plan.json')
    if plan.get('live_tests_paused_by_user'):
        raise ValueError('live tests paused by user; offline tuning only')
    fire_scope=validate_trial_fire_scope(plan,args.shots,args.fire_mode,shot_ceiling)
    if args.three_class_policy and (args.shots!=shot_ceiling or not plan.get('three_class_policy_validation_authorized')):
        raise ValueError('three-class trial scope required')
    if args.target_handoff and (args.shots!=2 or not plan.get('target_handoff_validation_authorized')):
        raise ValueError('two-shot target handoff trial scope required')
    if (plan.get('manual_restart_pending') or not plan.get('combined_runtime_validation_authorized') or
        not plan.get('camera_inputs_authorized') or (args.navigation and not plan.get('navigation_allowed')) or
        (args.auxiliary and not plan.get('auxiliary_inputs_authorized'))):
        raise ValueError('current combined training scope required')
    if args.shots and not args.auxiliary and not plan.get('secondary_disabled_confirmed'):raise ValueError('isolated main-shot trial needs observed secondary OFF')
    capture=plan['capture_id'];folder=ROOT/'evidence/telemetry/trials'/capture;path=folder/(args.run_name+'.jsonl')
    if path.exists():raise ValueError('existing combined run')
    budget=folder/'main-shot-budget.json';ledger=read(budget) if budget.exists() else {'reservations':[]}
    if len(ledger['reservations'])+args.shots>fire_scope['maximum_events'] or reserved_clicks(ledger)+fire_scope['requested_clicks']>fire_scope['maximum_clicks']:
        raise ValueError('capture fire event or physical click allowance exhausted')
    binding=WindowBinding(**read(ROOT/'evidence/live-window.json'));io=BoundedInput(Win32Backend(binding))
    weapons,actor,acquisition=load_main_pipeline(ROOT,max_shots=args.shots,max_engagement_range_km=args.max_distance)
    handoff=TrainingTargetHandoff() if args.target_handoff else None
    cycle=ThreeClassTrainingCycle(args.max_distance,skip_destroyer=args.skip_destroyer) if args.three_class_policy else None
    arena={'build':'13699633','map':'IDS_SPACES/00_CO_OCEAN','scenario':'ST_Test','width_km':36.,'height_km':36.}
    controller=CombatLoop(read(ROOT/'output/live-motion-profile.json'),arena,ROOT/'assets/parameters/13699633',binding,
        lambda x,n:not .5<x<35.5 or not .5<n<35.5,weapon_coordinator=weapons,main_executor=actor,focus_selector=cycle or handoff)
    runtime=CombatRuntime(controller,acquisition,capture,publish_projection_request,
        lambda shot:reserve_training_shot(budget,{'run':args.run_name,'number':shot['number'],'game_clock':shot['input_game_clock'],
            'fire_mode':shot['fire_mode'],'requested_clicks':shot['requested_clicks']},fire_scope['maximum_events'],maximum_clicks=fire_scope['maximum_clicks']),
        allow_navigation=args.navigation,allow_auxiliary=args.auxiliary,allow_fire=bool(args.shots),fire_mode=args.fire_mode)
    start=time.monotonic();failure=None;stopped=False;context=None;last_checked=None;last_frame=None;decision_latencies=[]
    with path.open('x',encoding='utf-8') as log:
        def emit(event):log.write(json.dumps(event)+'\n');log.flush()
        try:
            while time.monotonic()-start<args.seconds:
                if (SOURCE/'pause.json').exists():raise ValueError('probe capture stopped')
                io.check()
                if io.backend.user.GetAsyncKeyState(0x1B)&0x8000:raise ValueError('Escape stop requested')
                frame=read(SOURCE/'snapshot.json')
                if not frame or (frame.get('probe_sampling',{}).get('capture_limits') or {}).get('id')!=capture:
                    time.sleep(.004);continue
                identity=(frame['session'],frame['battle_serial'],frame['sequence'])
                if identity!=last_checked:
                    info=component_rows(frame,'battleInfo')[0]
                    if info.get('battleType')!='TrainingBattle' or info.get('scenario')!='ST_Test' or info.get('isReplayPlaying') is not False:
                        raise ValueError('reviewed live armor training required')
                    if context is None:context=identity[:2]
                    if context!=identity[:2]:raise ValueError('training battle changed')
                    last_checked=identity;last_frame=frame
                runtime.step(frame,read(SOURCE/'projection-snapshot.json'),io)
                for event in runtime.drain_events():
                    emit(event)
                    if handoff is not None and event['kind']=='shot_outcome' and event['number']==1:
                        handoff.observe_outcome(event)
                        emit({'kind':'global_handoff_requested','targets':handoff.selection,'after_shot':1})
                    if cycle is not None and event['kind']=='shot_outcome':
                        cycle.observe_outcome(event)
                        emit({'kind':'global_class_cycle_advanced','cycle':cycle.report()})
                if args.shots and len(actor.shots)>=args.shots and actor.active_shot is None:break
                time.sleep(.004)
        except Exception as error:failure=str(error)
        finally:
            try:runtime.close(io)
            except Exception as error:failure=(failure+'; ' if failure else '')+'shutdown: '+str(error)
            for event in runtime.drain_events():emit(event)
            # Navigation experiments retain capture time for a confirmed stop.
            # This cleanup is outside the running planner/aim worker.
            if args.navigation and context:
                try:
                    builder=WorldBuilder();feedback=ControlFeedback();last=None;deadline=time.monotonic()+120
                    while time.monotonic()<deadline:
                        io.check();f=read(SOURCE/'snapshot.json')
                        if not f or f.get('sequence')==last:time.sleep(.05);continue
                        if (f['session'],f['battle_serial'])!=context:raise ValueError('stop recovery context changed')
                        w=builder.build(f);last=w.sequence;current=Controls(w.telegraph,w.rudder_command)
                        if current==Controls(0,0) and abs(w.speed_knots)<.05:stopped=True;break
                        key=feedback.next_key(current,Controls(0,0),w.sequence,time.monotonic())
                        if key:io.key_pulse(key)
                    else:raise ValueError('stop recovery deadline reached')
                except Exception as error:failure=(failure+'; ' if failure else '')+'recovery: '+str(error)
            else:stopped=runtime.world is not None and runtime.world.telegraph==0 and runtime.world.speed_knots is not None and abs(runtime.world.speed_knots)<.05
            (SOURCE/'pause.json').write_text(json.dumps({'state':'paused','reason':'combined_training_finished'}))
    report={'capture_id':capture,'failure':failure,'shots':actor.shots,'checks':actor.checks,
        'tactical_jobs_submitted':runtime.worker.submitted,'tactical_jobs_completed':runtime.worker.completed,
        'accepted_decisions':runtime.accepted_decisions,'expired_decisions':runtime.discarded_decisions,
        'projection_replies':runtime.projections,'main_mouse_packets':actor.packets,'stopped_verified':stopped,
        'navigation_enabled':args.navigation,'auxiliary_enabled':args.auxiliary,
        'fire_mode':args.fire_mode,'fire_scope':fire_scope,
        'target_handoff_schedule':handoff.selection if handoff else None,
        'three_class_cycle':cycle.report() if cycle else None,'max_engagement_distance_km':args.max_distance,
        'all_requested_shots_observed':len(actor.shots)==args.shots and all('observed_hp_loss' in s for s in actor.shots),
        'runtime_source_sha256':hashlib.sha256((ROOT/'wows_autopilot/combat_runtime.py').read_bytes()).hexdigest()}
    (folder/(args.run_name+'-summary.json')).write_text(json.dumps(report,indent=2));print(json.dumps(report),flush=True)


if __name__=='__main__':main()
