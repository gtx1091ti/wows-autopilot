"""Stage capture fields locally, then bind one fresh formal HUD battle.

No queue, client launch, camera or gameplay input. Deployment is explicit and
only updates fields after the previous capture is confirmed paused.
"""
import argparse
from datetime import datetime,timezone
from dataclasses import asdict
import json
import os
from pathlib import Path
import shutil
import sys
import time

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools import run_director_training as host
from wows_autopilot.asymmetric_battle_plan import EXPERIMENT,BUILD,bind_staged_plan,observed_battle_binding,observed_battle_identity
from wows_autopilot.auto_hud_readiness import classify_hud_readiness
from wows_autopilot.battle_status import publish_waiting
from wows_autopilot.probe_readiness import check_live_rearm
from wows_autopilot.port_flow import PortFlow
from wows_autopilot.ship_identity import supported_ship
from wows_autopilot.duty_plan import validate_step, validate_requested_identity
from wows_autopilot.queue_return import QueueReturn, QueueReturned
from wows_autopilot.windows_input import WindowBinding,Win32Backend,InputFocusUnavailable
from wows_autopilot.training_profile import ASYMMETRIC,training_profile_limits
from wows_autopilot.world_state import WorldBuilder,component_rows
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.static_navigation_map import build_public_navigation_map


def make_stage(capture,*,seconds=1800,shots=200,fire_mode='salvo',secondary=True,consumables=True,role_default=False):
    caps=training_profile_limits(ASYMMETRIC)
    if (not isinstance(capture,str) or not capture or len(capture)>80 or
        any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in capture) or
        type(seconds) is not int or not 20<=seconds<=caps['max_duration_seconds'] or
        type(shots) is not int or not 0<=shots<=caps['max_fire_events'] or fire_mode not in ('single','salvo')):
        raise ValueError('explicit bounded asymmetric stage required')
    from wows_autopilot.training_profile import gunboat_budget
    per_hull=gunboat_budget(seconds) if role_default and shots==200 and fire_mode=='salvo' else 0
    return dict(experiment=EXPERIMENT,stage='capture_staged',capture_id=capture,build=BUILD,
        training_profile=ASYMMETRIC,full_battle_training_authorized=False,director_asymmetric_authorized=False,
        capture_limits={'id':capture,'purpose':ASYMMETRIC,'wall_seconds':2100,'samples':4200,'start_when':'battle_active'},
        training_seconds=seconds,max_navigation_inputs=seconds,navigation_allowed=True,
        camera_inputs_authorized=True,projection_camera_validation_authorized=True,
        fast_projection_enabled=True,auto_pause_implemented=True,record_battle_journal=True,automatic_hud_start=True,
        projection_map_calibration_enabled=True,manual_restart_pending=False,
        live_tests_paused_by_user=False,auxiliary_inputs_authorized=False,
        stop_recovery_authorized=False,recovery_seconds=0,max_recovery_inputs=0,
        secondary_lock_authorized=bool(secondary),max_secondary_locks=60 if secondary else 0,
        secondary_disabled_confirmed=not secondary,secondary_shutdown_authorized=False,secondary_shutdown_seconds=0,
        consumables_authorized=bool(consumables),consumable_limits=None,
        open_water_default_events=per_hull,allow_sap_mode=bool(shots and fire_mode=='salvo'),
        firing_allowed=bool(shots),max_main_fire_events=shots,max_main_fire_clicks=shots*(2 if fire_mode=='salvo' else 1),
        authorized_fire_modes=[fire_mode],structured_fire_validation_authorized=bool(shots),
        minimum_ready_guns=4 if shots and fire_mode=='salvo' else 1,
        main_battery_policy='prefer_full_allow_opportunistic',deployed=False,
        authorization='Single asymmetric battle only; execution requires fresh battle/HUD binding and an explicit execute command.',
        unfinished_cleanup_policy='halt and release input owner; never stop ship or toggle secondary fire under enemy fire')


def stage(args, *, requested_step=None):
    capture='asymmetric-battle-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    plan=make_stage(capture,seconds=args.seconds,shots=args.shots,fire_mode=args.fire_mode,
                    secondary=not args.no_secondary,consumables=not args.no_consumables,
                    role_default=getattr(args,'role_default',False))
    if requested_step is not None:
        if os.environ.get('WOWS_AUTO_TASK')=='1' or getattr(args,'auto_queue',False) or getattr(args,'take_over',False):
            raise ValueError('an operator-selected step requires a manual queue')
        plan['duty_step']=validate_step(requested_step)
    if os.environ.get('WOWS_AUTO_TASK')=='1' and (getattr(args,'auto_queue',False) or getattr(args,'take_over',False)):
        step=os.environ.get('WOWS_DUTY_STEP')
        if step is not None:
            plan['duty_step']=validate_step(json.loads(step))
            plan['authorization']='One scheduled battle only. Require the requested mode, ship and fresh HUD.'
    fields=host.read(ROOT/'sandbox/TelemetryProbe/fields.json')
    if not isinstance(fields,dict):raise ValueError('reviewed probe fields template unavailable')
    fields['wait_for_battle_shown']=True
    if args.deploy and (getattr(args,'auto_queue',False) or getattr(args,'take_over',False)):
        paused=check_live_rearm(host.SOURCE,host.sha(ROOT/'sandbox/TelemetryProbe/Main.py'))
    else:
        paused=host.read(host.SOURCE/'paused-status.json') or {}
    if args.deploy:
        from wows_autopilot.battle_keys import preflight,read_port
        state=read_port(host.SOURCE)
        card=plan.get('duty_step') or dict(mode=1,ship_choice=0)
        plan['control_preflight']=preflight(state,[card])
    if getattr(args,'take_over',False):fields.update(host.current_battle_fields(paused,capture))
    else:fields.update(host.next_battle_fields(paused,capture))
    # Preserve capacity for the ordinary half-second stream plus the
    # final event window. The probe enforces both the sub-budget and
    # the original capture cap, including during long battles.
    spare=plan['capture_limits']['samples']-2*(plan['training_seconds']+60)
    fields.update(revision=capture,include_diagnostics=False,include_port_progress=False,inspect_ship_motion=False,
        cruise_transition_samples=max(0,min(480,spare)) if plan['navigation_allowed'] else 0,
        enable_projection_queries=True,enable_fast_projection=True,include_projection_map_positions=True,
        sample_own_positions_60hz=True,enable_marker_feedback=not args.no_secondary,
        trace_limit=0,record_battle_journal=True,capture_feedback_events=True,capture_limits=plan['capture_limits'])
    path=ROOT/'output/asymmetric-battle-fields.json'
    path.write_text(json.dumps(fields,indent=2),encoding='utf8')
    plan.update(staged_fields=str(path),staged_fields_sha256=host.sha(path),
        source_sha256=host.sha(ROOT/'sandbox/TelemetryProbe/Main.py'),runtime_source_hashes=host.source_hashes())
    if args.deploy:
        if not args.authorized_capture:raise ValueError('deployment requires explicit --authorized-capture')
        if (not (host.SOURCE/'pause.json').exists() or paused.get('state')!='paused' or
            not (paused.get('sampling_active') is False or 'sampling_active' not in paused and paused.get('sampling_callback_registered') is False)):
            raise ValueError('previous capture must be confirmed paused before formal stage deployment')
        verified=host.read(ROOT/'output/probe-capture-limit-validation.json') or {}
        if (verified.get('passed') is not True or verified.get('source_sha256')!=plan['source_sha256'] or
            host.sha(host.SOURCE/'Main.py')!=plan['source_sha256']):
            raise ValueError('installed bounded probe source needs current validation')
        folder=ROOT/'evidence/telemetry/trials'/capture;folder.mkdir(parents=True,exist_ok=False)
        for name in ('fields.json','pause.json','paused-status.json'):
            if (host.SOURCE/name).is_file():shutil.copy2(host.SOURCE/name,folder/('previous-'+name))
        shutil.copy2(path,host.SOURCE/'fields.json');plan['deployed']=True
        host.validate_installed_sources(plan)
    target=ROOT/'output/asymmetric-battle-staged-plan.json'
    target.write_text(json.dumps(plan,ensure_ascii=False,indent=2),encoding='utf8')
    if args.deploy:
        (host.SOURCE/'pause.json').unlink()
        publish_waiting(ROOT/'output/live-battle-status.json',capture)
    return {'capture_id':capture,'deployed':args.deploy,'stage':'capture_staged','plan':str(target),
            'game_inputs_sent':0,'battle_binding':None,'execution_authorized':False,
            'probe_activation':'next_battle_event' if paused.get('event_rearm_protocol')==1 else 'load_updated_probe_once'}


def bind(args):
    plan=host.read(Path(args.staged_plan))
    host.validate_installed_sources(plan)
    frame=host.read(host.SOURCE/'snapshot.json')
    hud=host.read(ROOT/'output/asymmetric-hud-ready.json') or {}
    window=host.read(ROOT/'evidence/live-window.json') or {}
    result=bind_frame(plan,frame,hud,window,load_default_static_maps(),args.authorize_execution)
    return save_binding(result,frame,args.authorize_execution)


def bind_frame(plan,frame,hud,window,static_maps,authorize,*,now_utc=None):
    world=WorldBuilder(static_maps=static_maps).build(frame,now_utc or datetime.now(timezone.utc))
    envelope=build_public_navigation_map(ROOT,world,frame)
    return bind_staged_plan(plan,frame,world,hud,window,envelope,authorize_execution=authorize,now_utc=now_utc)


def staged_hud(plan,frame,window,now_utc):
    # The proposed identity comes from this observation. bind_staged_plan
    # still establishes the original match and budgets exactly once.
    candidate=dict(plan,battle_binding=observed_battle_binding(frame,plan),battle_identity=observed_battle_identity(frame,window))
    # Allow a transient, unknown hull in an unbound HUD to be classified as
    # unready. Named cards and known hulls must honour the mode immediately.
    if 'duty_step' in plan or supported_ship(candidate['battle_identity']['own_parameter_id']):
        validate_requested_identity(plan,candidate['battle_identity']['own_parameter_id'],candidate['battle_binding'])
    return classify_hud_readiness(candidate,frame,WindowBinding(**window),now_utc)


def await_binding(staged_path,timeout):
    plan=host.read(Path(staged_path))
    if (not isinstance(plan,dict) or plan.get('stage')!='capture_staged' or
            plan.get('status')=='cancelled_before_start' or plan.get('deployed') is not True):
        raise ValueError('deployed asymmetric capture required before queue')
    host.validate_installed_sources(plan)
    window=host.read(ROOT/'evidence/live-window.json');backend=Win32Backend(WindowBinding(**window))
    static_maps=load_default_static_maps();deadline=time.monotonic()+timeout
    context=None;last_frame=None;reason='waiting_for_staged_capture'
    # Read-only pre-battle timing (2026-12-09): when does a snapshot of this capture first exist, when does it first
    # carry battleInfo/map while battle_started is still false (loading/countdown window), when does the battle
    # start and when is the binding done. Measures whether preparation can move before the battle starts.
    timing={'capture_id':plan['capture_id'],'clock':'time.monotonic','queue_wait_started':time.monotonic()}
    # Live battle 4: binding took 75 s after battle start with no trace of where. Record each wait-reason change.
    # Live battle 5: the runner waited the whole battle unbound and died on pause; nothing had been written.
    # The file is now rewritten on every reason change and on exit (evidence only, never blocks).
    timing['reason_changes']=[];timing['reason_counts']={}
    timing_path=ROOT/'evidence/telemetry/trials'/plan['capture_id']/'prebattle-timing.json'
    attempt=host.read(timing_path.parent/'port-queue-attempt.json')
    monitor=None
    if isinstance(attempt,dict) and attempt.get('state')=='reserved' and attempt.get('capture_id')==plan['capture_id']:
        monitor=QueueReturn.create(attempt.get('origin'))
    flow=PortFlow.installed(host.SOURCE) if monitor else None
    next_poll=0.
    def save_timing():
        try:timing_path.write_text(json.dumps(timing,ensure_ascii=False,indent=2),encoding='utf8')
        except (OSError,TypeError,ValueError):pass
    def note(value):
        changes=timing['reason_changes'];timing['reason_counts'][value]=timing['reason_counts'].get(value,0)+1
        if not changes or changes[-1][1]!=value:
            changes.append([round(time.monotonic(),3),value]);save_timing()
    def mark(name,frame=None):
        if name in timing:return
        timing[name]=time.monotonic()
        if frame is not None:timing[name+'_frame']={k:frame.get(k) for k in ('utc','sequence','game_clock','battle_started')}
    while time.monotonic()<deadline:
        if os.environ.get('WOWS_AUTO_TASK')=='1' and (ROOT/'output/auto-task-stop.json').exists():
            note('auto_task_stopped');save_timing();raise InterruptedError('auto task stop requested')
        if (host.SOURCE/'pause.json').exists():note('staged_capture_paused');save_timing();raise ValueError('staged capture paused')
        f=host.read(host.SOURCE/'snapshot.json') or {}
        limits=(f.get('probe_sampling') or {}).get('capture_limits') or {}
        if limits.get('id')==plan['capture_id']:
            monitor=None
            mark('first_capture_snapshot',f)
            if not f.get('battle_started'):
                mark('first_prebattle_snapshot',f)
                if component_rows(f,'battleInfo'):mark('first_prebattle_battle_info',f)
            else:mark('first_battle_started_snapshot',f)
        elif monitor and flow and not monitor.finished and time.monotonic()>=next_poll:
            next_poll=time.monotonic()+.25
            try:current_view=flow.read(terminal=True)
            except RuntimeError:
                monitor=None  # Never resolve a reservation across a client change.
            else:
                evidence=monitor.observe(current_view[0] if current_view else None,now=time.time(),build=flow.build)
                if evidence:
                    timing['queue_return']=evidence
                    note('returned_to_port')
                    raise QueueReturned(monitor.origin,evidence)
        if limits.get('id')!=plan['capture_id'] or not f.get('battle_started'):
            time.sleep(.05);continue
        current=(f.get('session'),f.get('battle_serial'))
        if context is not None and current!=context:raise ValueError('staged capture battle changed')
        context=current
        if f.get('sequence')==last_frame:
            time.sleep(.025);continue
        last_frame=f.get('sequence');now=datetime.now(timezone.utc)
        if not component_rows(f,'battleInfo'):
            reason='waiting_for_battle_information';note(reason);continue
        try:
            refreshed=backend.after_client_reload()
        except InputFocusUnavailable:
            reason='waiting_for_game_focus';note(reason);time.sleep(.1);continue
        if refreshed is not backend:
            backend=refreshed;window=asdict(backend.binding)
            (ROOT/'evidence/live-window.json').write_text(json.dumps(window,indent=2),encoding='utf8')
        hud=staged_hud(plan,f,window,now)
        if not hud['ready']:
            reason=hud['reason'];note(reason);continue
        if (isinstance(attempt,dict) and attempt.get('capture_id')==plan['capture_id']
                and attempt.get('state')=='reserved' and 'selected_ship_id' in attempt):
            if attempt.get('duty_step') != plan.get('duty_step'):
                raise ValueError('queued plan differs from staged duty step')
            expected=attempt['selected_ship_id']
            if not supported_ship(expected) or hud['marker'].get('own_parameter_id')!=expected:
                note('queued_ship_identity_mismatch')
                raise ValueError('battle HUD differs from the selected ship card')
        # Live 2026-12-09: a focus loss during the countdown ended the runner. Binding sends no input;
        # wait for the foreground (the deadline and F12 stop still apply).
        try:backend.assert_target()
        except InputFocusUnavailable:
            reason='waiting_for_game_focus';note(reason);time.sleep(.1);continue
        try:result=bind_frame(plan,f,hud['marker'],window,static_maps,True)
        except ValueError as error:
            reason=str(error);note(reason[:160]);continue
        saved=save_binding(result,f,True);mark('bound',f)
        try:
            folder=ROOT/'evidence/telemetry/trials'/plan['capture_id']
            (folder/'prebattle-timing.json').write_text(json.dumps(timing,ensure_ascii=False,indent=2),encoding='utf8')
        except (OSError,TypeError,ValueError):pass  # timing is evidence only; never blocks the battle
        return saved
    raise TimeoutError('staged formal HUD wait expired: '+reason)


def save_binding(result,frame,authorize):
    output=ROOT/('output/asymmetric-battle-live-plan.json' if authorize else 'output/asymmetric-battle-bound-preview.json')
    old=host.read(output) or {}
    if authorize and old.get('capture_id')==result['capture_id']:
        raise ValueError('capture already bound; do not renew battle budgets')
    folder=ROOT/'evidence/telemetry/trials'/result['capture_id'];folder.mkdir(parents=True,exist_ok=True)
    plan_text=json.dumps(result,ensure_ascii=False,indent=2)
    if authorize:
        frame_text=json.dumps(frame,ensure_ascii=False)
        with (folder/'asymmetric-bind-frame.json').open('x',encoding='utf8') as stream:
            stream.write(frame_text)
        with (folder/'asymmetric-bound-plan.json').open('x',encoding='utf8') as stream:
            stream.write(plan_text)
    output.write_text(plan_text,encoding='utf8')
    return {'capture_id':result['capture_id'],'stage':'battle_bound','plan':str(output),
        'battle_identity':result['battle_identity'],'battle_binding':result['battle_binding'],
        'consumable_limits':result['consumable_limits'],'execution_authorized':authorize,'game_inputs_sent':0}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__);commands=parser.add_subparsers(dest='command',required=True)
    prepare=commands.add_parser('stage');prepare.add_argument('--deploy',action='store_true')
    prepare.add_argument('--authorized-capture',action='store_true');prepare.add_argument('--seconds',type=int,default=1800)
    prepare.add_argument('--shots',type=int,default=200);prepare.add_argument('--fire-mode',choices=('single','salvo'),default='salvo')
    prepare.add_argument('--no-secondary',action='store_true');prepare.add_argument('--no-consumables',action='store_true')
    binding=commands.add_parser('bind');binding.add_argument('--staged-plan',default=str(ROOT/'output/asymmetric-battle-staged-plan.json'))
    binding.add_argument('--authorize-execution',action='store_true')
    args=parser.parse_args(argv);result=stage(args) if args.command=='stage' else bind(args)
    print(json.dumps(result,ensure_ascii=False));return result


if __name__=='__main__':main()
