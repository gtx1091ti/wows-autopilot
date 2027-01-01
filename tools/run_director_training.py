"""Bounded Ocean test of the actual whole-battle decision path.

Navigation, secondary priority and per-name R/T limits are explicitly staged.
Full-battle limits require training exit; queue and ammunition inputs remain excluded.
The HUD marker is an observation acknowledgment, not a substitute for live
frame, capture, ship, plan, weapon, and original strategic-lease validation.
"""
import argparse
from array import array
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from wows_autopilot.client_data import profile as client_profile
from wows_autopilot.combat_loop import CombatLoop
from wows_autopilot.combat_runtime import CombatRuntime
from wows_autopilot.director_training_bridge import DirectorTrainingBridge
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.fire_budget import main_reservations, reserved_clicks, validate_trial_fire_scope,reserve_profiled_shot
from wows_autopilot.training_profile import SHORT,FULL,ASYMMETRIC,training_profile_limits,validate_profile_capture,consumable_profile_limits
from wows_autopilot.main_factory import load_main_pipeline
from wows_autopilot.contact_replay import SightDeltas
from wows_autopilot.training_execution import TrainingExecutionGate
from wows_autopilot.training_scope import BoundedTrainingScope
from wows_autopilot.windows_input import BoundedInput, Win32Backend, WindowBinding,InputFocusUnavailable,ViewportChanged,OperatorTakeover
from wows_autopilot.viewport_contract import ViewportRefresh
from wows_autopilot.world_state import component_rows, WorldBuilder
from wows_autopilot.control_rollout import MotionParameters
from wows_autopilot.navigation_validation import validate_navigation
from wows_autopilot.stop_recovery import StopRecovery
from wows_autopilot.weapon_ui import decode_main_ui
from wows_autopilot.secondary_state import SecondaryShutdown,decode_secondary_state
from wows_autopilot.training_terminal import classify_bound_battle_end,BattleEndTransitionGuard
from wows_autopilot.log_identity import recorder_identity
from wows_autopilot.sandbox_replay_codec import REPLAY_NAMES, SandboxReplayWriter
from wows_autopilot.received_fire import ReceivedFire
from wows_autopilot.battle_status import BattleSandbox,current_heading_forecast,publish_status
from wows_autopilot.battle_archive import snapshot_sources,finalize_archive,collect_probe_journal,snapshot_installed_probe
from wows_autopilot.archive_storage import compress_finished_battle
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.navigation_map_binding import validate_navigation_map_binding
from wows_autopilot.auto_hud_readiness import classify_hud_readiness
from wows_autopilot.consumable_budget import observed_consumable_budget
from wows_autopilot.asymmetric_battle_plan import validate_bound_plan,validate_asymmetric_frame,initial_consumable_budget,bound_own_ship_destroyed
from tools.run_moving_aim_lab import SOURCE, publish_projection_request, read as _read_json


def read(path):
    result = _read_json(path)
    if result and path == SOURCE/'snapshot.json':
        from wows_autopilot.auto_hud_readiness import fill_empty_health
        fill_empty_health(result)
    return result



from wows_autopilot.runtime_paths import game_executable

MAP_NAME = 'IDS_SPACES/00_CO_OCEAN'
SOURCES = (
    'output/controlled-motion-candidate-v8.json',
    'output/controlled-motion-candidate-v9.json',
    'tools/run_director_training.py', 'tools/director_training_worker.cjs',
    'tools/run_asymmetric_battle.py','tools/prepare_asymmetric_battle.py',
    'wows_autopilot/director_training_bridge.py', 'wows_autopilot/foundation_replay_bridge.py',
    'wows_autopilot/decision_foundation.js', 'wows_autopilot/battle_director.js',
    'wows_autopilot/sustained_tactics.js', 'wows_autopilot/combat_loop.py',
    'wows_autopilot/combat_runtime.py', 'wows_autopilot/tactical_worker.py',
    'wows_autopilot/training_scope.py', 'wows_autopilot/training_execution.py',
    'wows_autopilot/main_factory.py', 'wows_autopilot/main_weapon_executor.py',
    'wows_autopilot/windows_input.py', 'wows_autopilot/fire_budget.py',
    'wows_autopilot/navigation_validation.py', 'wows_autopilot/stop_recovery.py',
    'wows_autopilot/control_feedback.py', 'wows_autopilot/control_rollout.py', 'wows_autopilot/motion_observer.py',
    'wows_autopilot/position_speed.py',
    'wows_autopilot/structured_target_motion.py', 'wows_autopilot/structured_main_aim.py',
    'wows_autopilot/vessel_motion.py', 'wows_autopilot/motion_moments.py',
    'wows_autopilot/contact_estimator.py', 'wows_autopilot/contact_tracks.py',
    'wows_autopilot/tracked_lead.py', 'wows_autopilot/contact_replay.py',
    'wows_autopilot/structured_lead.py', 'wows_autopilot/impact_aim_policy.py',
    'wows_autopilot/projection_geometry.py', 'wows_autopilot/main_reload_edge.py',
    'wows_autopilot/sight_drift.py', 'wows_autopilot/game_visibility.py',
    'wows_autopilot/cadenced_aim.py', 'wows_autopilot/camera_trajectory.py', 'wows_autopilot/target_acquisition.py',
    'wows_autopilot/weapon_ui.py', 'wows_autopilot/world_state.py',
    'wows_autopilot/ship_identity.py', 'wows_autopilot/main_lock_decoder.py',
    'wows_autopilot/carrier_search.py', 'wows_autopilot/engagement_line.js',
    'wows_autopilot/ranging_semantics.py', 'wows_autopilot/torpedo_hud.py',
    'wows_autopilot/sandbox_replay_codec.py','wows_autopilot/replay_retention.py',
    'wows_autopilot/fast_weapon_observation.py', 'wows_autopilot/weapon_coordinator.py',
    'wows_autopilot/moving_aim_request.py', 'wows_autopilot/fire_freshness.py', 'wows_autopilot/battle_support.py',
    'wows_autopilot/secondary_state.py',
    'wows_autopilot/training_terminal.py',
    'wows_autopilot/training_profile.py','wows_autopilot/consumable_observation.py',
    'wows_autopilot/reload_view_cycle.py',
    'wows_autopilot/main_reload_observation.py','assets/ui/13699633/schlieffen-reload-seconds.json',
    'wows_autopilot/main_fire_policy.py','wows_autopilot/battle_status.py',
    'wows_autopilot/battle_archive.py',
    'wows_autopilot/archive_storage.py',
    'assets/ballistics/13699633/main-ap-arcs.json',
    'assets/ui/13699633/gui/data/Components.xml',
    'assets/ui/13699633/gui/unbound2/pc/crosshair/crosshair_indicators.unbound',
)


def sandbox_motion_sample(runtime,world,display):
    """The pre-step publication may have no seed until runtime.step returns."""
    sample=getattr(runtime,'_motion_sample',None)
    if (sample is None or sample.sequence!=world.sequence or sample.game_clock!=world.game_clock or
            sample.session!=world.source_session or sample.battle_serial!=world.battle_serial):
        return None,False
    saved=display.get('motion_seed') or {}
    return sample,(saved.get('sequence')!=sample.sequence or saved.get('clock')!=sample.game_clock)


def report_runtime_failure(event, capture, accepted):
    """Persist the first failure and sparse repeats even in replay-only runs."""
    from wows_autopilot.error_log import record
    total=event.get('total',0)
    if type(total) is not int or total<=0 or total & (total-1):
        return
    record(ROOT,'runtime_error_recovered',
           str(event.get('error',''))+'\n'+str(event.get('traceback','')),
           capture=capture,source_frame=event.get('source_frame'),accepted=accepted,total=total)


def compact_ui_receipt(event):
    """Retain UI acknowledgments separately from successful input insertion."""
    kind=event.get('kind')
    if kind in ('shot_input_deferred','shot_input_deferred_for_focus','shot_input_failed'):
        # An interrupted sequence may already have inserted a press. Keep
        # its original status; never convert it into a successful sequence.
        progress=event.get('input_progress')
        if not isinstance(progress,dict):progress={}
        if not (event.get('input_inserted') or progress.get('mouse_down_attempts')
                or progress.get('transport_outcome_unverified')):
            return None
        return dict(kind=kind,number=event.get('number'),input_game_clock=event.get('input_game_clock'),
                    input_inserted=event.get('input_inserted'),completed_clicks=progress.get('completed_clicks'),
                    sequence_complete=progress.get('sequence_complete'),
                    transport_outcome_unverified=progress.get('transport_outcome_unverified'))
    if kind=='support_acknowledgment':
        action=event.get('action')
        if not isinstance(action,dict) or action.get('kind')!='secondary_lock':return None
        return dict(kind='secondary_marker_receipt',source_frame=event.get('sequence'),
                    target_id=action.get('target_id'),confirmed=event.get('confirmed'),
                    elapsed_s=event.get('ack_elapsed_s'))
    if kind=='torpedo_slot_trial':
        return {k:event.get(k) for k in ('kind','source_frame','previous','phase','target')}
    if kind=='torpedo_cycle' and event.get('action')=='waiting_reload' and event.get('solution'):
        solution=event['solution']
        return dict(kind='torpedo_view_check',source_frame=event.get('source_frame'),
                    target_id=event.get('target'),camera_yaw=solution.get('camera_yaw'),
                    rows=[{k:row.get(k) for k in ('launcher','bearing','raw_bearing','tube_yaw',
                        'error','seconds','rotated','fit_samples','plan_turn','plan_age')}
                          for row in solution.get('launchers',[])[:4]])
    if kind=='torpedo_cycle' and event.get('action')=='return':
        # A reload observation is not a hit or damage attribution.
        return dict(kind='torpedo_mode_receipt',source_frame=event.get('source_frame'),
                    reason=event.get('reason'),target_id=event.get('target'),
                    observed_reloads=event.get('confirmed_launchers'))
    return None


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def next_battle_fields(paused,capture):
    return {'enable_event_rearm':True,'arm_next_battle':{
        'previous_session':paused.get('session'),
        'previous_capture_id':(paused.get('capture_limits') or {}).get('id'),
        'capture_id':capture}}


def current_battle_fields(paused,capture):
    """feedback.md 33: start a new capture inside the battle that is already running (mid-battle takeover)."""
    return {'enable_event_rearm':True,'wait_for_battle_shown':False,'arm_current_battle':{
        'previous_session':paused.get('session'),
        'previous_capture_id':(paused.get('capture_limits') or {}).get('id'),
        'capture_id':capture}}


def source_hashes():
    names=set(SOURCES)
    names.update('tools/'+tool+'.py' for tool in ('build_plate_views','build_armor_exposure',
        'build_aim_policies','build_live_ship_facts','build_tactical_catalog','extract_ship_catalog'))
    names.update(p.relative_to(ROOT).as_posix() for p in (ROOT/'wows_autopilot/client_data').glob('*.py'))
    for folder in ('assets/fleet','assets/ballistics/13699633','assets/ballistics/13699633/coasts'):
        names.update(p.relative_to(ROOT).as_posix() for p in (ROOT/folder).glob('*.json'))
    for folder in ('plate-views','aim-policies'):
        names.update(p.relative_to(ROOT).as_posix() for p in (ROOT/'assets/fleet'/folder).glob('*.bin'))
    for extension in ('*.py','*.js'):
        names.update(path.relative_to(ROOT).as_posix() for path in (ROOT/'wows_autopilot').glob(extension))
    return {name: sha(ROOT/name) for name in sorted(names)}


def port_reservation_summary(folder,capture):
    """Keep the detector and any automatically selected ship, never a click receipt."""
    data=read(folder/'port-queue-attempt.json')
    if (not isinstance(data,dict) or data.get('capture_id')!=capture or data.get('state')!='reserved'
            or data.get('detector') not in ('solo_header','native_dock','ocr') or type(data.get('ocr_loaded')) is not bool):
        return None
    result=dict(kind='port_queue_reservation',detector=data['detector'],ocr_loaded=data['ocr_loaded'])
    if 'selected_ship_id' in data:
        from wows_autopilot.ship_identity import supported_ship
        if not supported_ship(data['selected_ship_id']):return None
        result['selected_ship_id']=data['selected_ship_id']
    return result


def finalize_with_outcome(folder, summary_path):
    """An optional result report must never prevent raw evidence finalization."""
    from wows_autopilot.battle_outcome import write_outcome
    try:
        write_outcome(summary_path,folder/'battle-outcome.json')
    except Exception as error:
        try:summary_hash=sha(summary_path)
        except OSError:summary_hash=None
        failure={'exception_type':type(error).__name__,'message':str(error),
                 'summary_sha256':summary_hash,'outcome_generated':False}
        try:(folder/'battle-outcome-error.json').write_text(json.dumps(failure,ensure_ascii=False,indent=2),encoding='utf8')
        except OSError as write_error:print(json.dumps({'battle_outcome_error_record_failed':str(write_error)}),flush=True)
    return finalize_archive(folder)


def ocean_public_map():
    """Check existing static evidence; retain its unresolved navigation flags."""
    folder = ROOT/'assets/maps/13699633/00_CO_ocean'
    manifest = read(folder/'manifest.json')
    scale = read(ROOT/'output/map-scale-validation.json')
    if not manifest or manifest.get('build') != '13699633' or manifest.get('space') != '00_CO_ocean':
        raise ValueError('bound Ocean map manifest required')
    for name in ('terrain.bin', 'space.settings', 'space.bin'):
        evidence = manifest['resources'][name]
        if (folder/name).stat().st_size != evidence['bytes'] or sha(folder/name) != evidence['sha256']:
            raise ValueError('Ocean map asset changed: '+name)
    grid = manifest['decoded_grid']
    values = array('f')
    with (folder/'heights.f32').open('rb') as stream:
        values.fromfile(stream, grid['width']*grid['height'])
        if stream.read(1):
            raise ValueError('unexpected Ocean height grid length')
    if sys.byteorder != 'little':
        values.byteswap()
    minimum, maximum = min(values), max(values)
    if (not all(math.isfinite(v) for v in values) or maximum >= 0 or
            not math.isclose(minimum, grid['height_min_raw'], abs_tol=1e-6) or
            not math.isclose(maximum, grid['height_max_raw'], abs_tol=1e-6)):
        raise ValueError('Ocean height evidence is not entirely below raw zero')
    if (not scale or scale.get('map') != MAP_NAME or
            not all(abs(scale.get(k, 0)-36) < .01 for k in ('width_km', 'height_km'))):
        raise ValueError('recorded Ocean metric scale required')
    return {'mapName': MAP_NAME, 'calibrationId': '13699633/Ocean/36km/static-grid-and-recorded-scale',
        'source': 'Existing package manifest and all-negative decoded height grid; recorded 35.9963 km square scale rounded to 36 km. Navigation remains unverified.',
        'frame': 'centered_east_north_km', 'widthKm': 36., 'heightKm': 36.,
        'obstacles': [], 'searchWaypoints': [{'x': 0., 'n': 0.}, {'x': 0., 'n': 9.},
            {'x': -9., 'n': 0.}, {'x': 9., 'n': 0.}, {'x': 0., 'n': -9.}],
        'evidence': {'manifest_sha256': sha(folder/'manifest.json'), 'height_grid_sha256': sha(folder/'heights.f32'),
            'scale_sha256': sha(ROOT/'output/map-scale-validation.json'),
            'height_min_raw': minimum, 'height_max_raw': maximum, 'all_grid_points_below_raw_zero': True,
            'navigation_verified': manifest['navigation_verified'],
            'grid_world_transform_verified': manifest['grid_world_transform_verified']}}


def validate_plan(plan, args):
    if not isinstance(plan, dict) or plan.get('experiment') != 'director_training':
        raise ValueError('dedicated director training plan required')
    for key in ('director_training_authorized', 'camera_inputs_authorized', 'deployed',
                'fast_projection_enabled', 'projection_camera_validation_authorized', 'auto_pause_implemented'):
        if plan.get(key) is not True:
            raise ValueError('explicit director plan flag required: '+key)
    navigation = bool(getattr(args, 'navigation', False))
    secondary = bool(getattr(args, 'secondary', False))
    full=bool(getattr(args,'full_battle',False));consumables=bool(getattr(args,'consumables',False))
    profile=FULL if full else SHORT;caps=training_profile_limits(profile)
    if plan.get('training_profile',SHORT)!=profile or plan.get('full_battle_training_authorized',False) is not full:
        raise ValueError('explicit matching training profile required')
    if full and not navigation:raise ValueError('complete battle trial requires navigation')
    expected_consumables={name:limit if consumables else 0 for name,limit in consumable_profile_limits(profile).items()}
    if (plan.get('consumables_authorized',False) is not consumables or
        plan.get('consumable_limits',{'damage_control':0,'repair':0,'hydro':0})!=expected_consumables):
        raise ValueError('matching per-name consumable limits required')
    for key in ('live_tests_paused_by_user', 'manual_restart_pending', 'auxiliary_inputs_authorized'):
        if plan.get(key) is not False:
            raise ValueError('director first phase requires false flag: '+key)
    if plan.get('navigation_allowed') is not navigation or plan.get('build') != '13699633':
        raise ValueError('matching navigation scope and reviewed build required')
    if plan.get('secondary_lock_authorized',False) is not secondary or plan.get('max_secondary_locks',0)!=(6 if secondary else 0):
        raise ValueError('matching bounded secondary priority scope required')
    if secondary and (plan.get('secondary_shutdown_authorized') is not True or plan.get('secondary_shutdown_seconds')!=10):
        raise ValueError('secondary phase needs bounded automatic disable cleanup')
    maximum_navigation = plan.get('max_navigation_inputs')
    if type(maximum_navigation) is not int or (not navigation and maximum_navigation != 0) or (
            navigation and not 1 <= maximum_navigation <= args.seconds+1):
        raise ValueError('bounded strategic navigation pulse budget required')
    recovery = plan.get('recovery_seconds', 0)
    if navigation and (plan.get('stop_recovery_authorized') is not True or recovery != 120 or plan.get('max_recovery_inputs') != 12):
        raise ValueError('navigation needs an independent bounded stop-recovery allowance')
    if plan.get('minimum_ready_guns') != (4 if args.shots and args.fire_mode=='salvo' else 1):
        raise ValueError('explicit four-mount readiness required for this full-battery trial')
    if type(plan.get('training_seconds')) is not int or not args.seconds <= plan['training_seconds'] <= (caps['max_duration_seconds'] if full else (120 if navigation else 60)):
        raise ValueError('training duration exceeds staged plan')
    capture = plan.get('capture_id')
    if not isinstance(capture, str) or not capture or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in capture):
        raise ValueError('safe explicit capture identity required')
    limits = plan.get('capture_limits') or {}
    validate_profile_capture(profile,limits)
    if (limits.get('id') != capture or
            type(limits.get('wall_seconds')) not in (int, float) or not args.seconds+recovery+(10 if secondary else 0)+5 <= limits['wall_seconds'] <= caps['max_capture_wall_seconds']):
        raise ValueError('bounded projection-enabled capture plan required')
    hashes=validate_installed_sources(plan)
    scope = validate_trial_fire_scope(plan, args.shots, args.fire_mode,caps['max_fire_events'] if full else (3 if navigation else 2),profile=profile)
    if not 0 <= scope['maximum_clicks'] <= (caps['max_clicks'] if full else (6 if navigation else 4)):
        raise ValueError('bounded physical main-click allowance exceeded')
    if args.shots and plan.get('structured_fire_validation_authorized') is not True:
        raise ValueError('main fire requires reviewed pipeline')
    if plan.get('secondary_disabled_confirmed') is not (not secondary):
        raise ValueError('initial secondary state differs from declared phase')
    return scope, hashes


def validate_installed_sources(plan):
    """Identical source/config checks for either explicit execution profile."""
    if not isinstance(plan,dict):raise ValueError('explicit installed-source plan required')
    limits=plan['capture_limits']
    fields = read(SOURCE/'fields.json')
    if (not fields or fields.get('capture_limits') != limits or
            fields.get('enable_projection_queries') is not True or fields.get('enable_fast_projection') is not True or
            fields.get('include_diagnostics') is not False or fields.get('inspect_ship_motion') is not False):
        raise ValueError('installed probe fields differ from director plan')
    if plan.get('experiment')=='director_asymmetric_battle' and (fields.get('record_battle_journal') is not True or
            fields.get('include_projection_map_positions') is not True):
        raise ValueError('formal capture requires complete journal and map projection fields')
    if sha(SOURCE/'Main.py') != plan.get('source_sha256') or sha(SOURCE/'fields.json') != plan.get('staged_fields_sha256'):
        raise ValueError('installed probe source/config hash mismatch')
    hashes = source_hashes()
    if plan.get('runtime_source_hashes') != hashes:
        raise ValueError('director runtime source hashes need current review')
    return hashes


def validate_asymmetric_plan(plan,args):
    validate_bound_plan(plan,args)
    report=plan.get('public_map_report') or {}
    for record in (report.get('image'),report.get('source_manifest')):
        if not isinstance(record,dict):raise ValueError('formal map image and manifest evidence required')
        path=Path(record.get('relative_path',''))
        if path.is_absolute() or '..' in path.parts or not path.as_posix().startswith('assets/maps/'+client_profile.build()+'/') or sha(client_profile.data_root(ROOT)/path)!=record.get('sha256'):
            raise ValueError('formal map source artifact changed')
    hashes=validate_installed_sources(plan)
    limits=training_profile_limits(ASYMMETRIC,parameter_id=plan['battle_identity']['own_parameter_id'])
    scope=validate_trial_fire_scope(plan,args.shots,args.fire_mode,limits['max_fire_events'],profile=ASYMMETRIC)
    if args.shots and plan.get('structured_fire_validation_authorized') is not True:
        raise ValueError('formal main fire requires reviewed pipeline')
    return scope,hashes


def validate_frame(frame, capture, context=None, *, require_stopped=True):
    info = component_rows(frame, 'battleInfo')
    own = frame.get('own_ship') or {}
    if (frame.get('schema') != 2 or frame.get('battle_started') is not True or len(info) != 1 or
            info[0].get('battleType') != 'TrainingBattle' or info[0].get('scenario') != 'ST_Test' or
            info[0].get('mapName') != MAP_NAME or info[0].get('isReplayPlaying') is not False or
            str(frame.get('game_version', '')).split(',')[-1].strip() != '13699633' or
            (own.get('parameter_binding') or {}).get('parameter_id') != 4074714928 or
            (frame.get('probe_sampling', {}).get('capture_limits') or {}).get('id') != capture):
        raise ValueError('fresh bound Schlieffen/Ocean armor training required')
    identity = (frame.get('session'), frame.get('battle_serial'))
    if not identity[0] or type(identity[1]) is not int or identity[1] < 1 or context is not None and identity != context:
        raise ValueError('training battle identity changed or absent')
    age = (datetime.now(timezone.utc)-datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)).total_seconds()
    if not 0 <= age <= .75:
        raise ValueError('director capture frame stale or future')
    cruise = {row.get('type'): row for row in component_rows(frame, 'cruise')}
    if require_stopped and (0 not in cruise or 1 not in cruise or cruise[0].get('state') != 0 or cruise[1].get('state') != 0 or
            type(cruise[0].get('value')) not in (int, float) or abs(cruise[0]['value']) > .05 or
            type(cruise[1].get('value')) not in (int, float) or abs(cruise[1]['value']) > .02):
        raise ValueError('stationary neutral-control director phase required')
    return identity


# In a full match OperatorControl owns the takeover key. F12 and the daemon's stop
# file still stop and release input. Standalone calibration keeps its own keys.
AUTO_TASK_STOP = ROOT/'output/auto-task-stop.json'


def departure_feedback(runtime):
    """Summarize HUD receipts, not the number of inserted key packets."""
    feedback=getattr(getattr(runtime,'controller',None),'feedback',None)
    misses=getattr(feedback,'departure_misses',None)
    opened=getattr(feedback,'departure_open',None)
    if type(misses) is not int or type(opened) is not bool:
        return None
    return dict(neutral_since_start=opened,unanswered_steps=misses,
                reactivation_tried=getattr(runtime,'_activation_tried',False) is True)


def guest_activation_guard():
    if os.environ.get('WOWS_AUTO_TASK')!='1' or AUTO_TASK_STOP.exists():return False
    status=read(SOURCE.parent/'AutoTask'/'auto-task.json') or {}
    stamp=status.get('at')
    for key,variable in (('session','WOWS_FOCUS_SESSION'),('halt_token','WOWS_FOCUS_HALT'),('run_token','WOWS_FOCUS_RUN')):
        if variable in os.environ and str(status.get(key))!=os.environ[variable]:return False
    return (status.get('guard') is True and status.get('in_battle') is True and
            type(stamp) in (float,int) and 0<=time.time()-stamp<=10)


class TerminalView:
    """At most one scoped return to wide view, before the battle UI goes away."""
    def __init__(self):
        self.attempted = None
        self.done = False
        self.seen = None

    def observe(self, lifecycle, runtime, gate, io, world, frame, now_game, now_mono,
                still_active, emit):
        if self.done or self.seen == world.sequence or not lifecycle.get('hold_inputs'):
            return
        self.seen = world.sequence
        if not lifecycle.get('roster_eliminated') or runtime.input_handoff is not None:
            return
        if lifecycle.get('source_sequence') != world.sequence or frame.get('battle_started') is not True:
            return
        cameras = component_rows(frame, 'camera')
        if len(cameras) != 1:
            return
        camera = cameras[0]
        if (camera.get('observing') is not False or not runtime._own_view(frame,camera)
                or camera.get('isAnimating') is not False):
            return
        def report(status):
            emit(dict(kind='end_view',state=status,source_frame=world.sequence,
                      attempted_at=self.attempted,roster_count=lifecycle['roster_count']))
        if camera.get('isBinocular') is False:
            self.done = True
            report('confirmed_wide' if self.attempted is not None else 'already_wide')
            return
        if self.attempted is not None or camera.get('isBinocular') is not True:
            return
        if not 0 <= now_game-world.game_clock <= .5 or not still_active():
            return
        # A view transition may already be in flight from the preceding frame.
        previous = next((r for r in reversed(gate.input_events)
                         if r.get('kind') == 'camera_key' and r.get('key') == 'shift'), None)
        if previous and now_game-previous['now_game'] < .75:
            report('awaiting_previous_shift')
            return
        if not gate.current():
            report('no_current_camera_lease')
            return
        gate.observe(world,frame,now_game,now_mono)
        io.check()
        if not still_active():
            return
        self.attempted = world.sequence
        io.key_pulse('shift')
        report('requested_wide')


def stop_reason(raw_io, *, calibration=False):
    if AUTO_TASK_STOP.exists():
        return 'Auto task disabled'
    if raw_io.backend.user.GetAsyncKeyState(0x7B) & 0x8000:
        return 'F12 emergency stop'
    if calibration and raw_io.backend.user.GetAsyncKeyState(0x1B) & 0x8000:
        return 'Escape stop requested'
    return None


def operator_stop(raw_io):
    return stop_reason(raw_io,calibration=getattr(raw_io.backend,'stop_on_escape',False)) is not None


def recover_stop(raw_io, capture, context, plan, emit, frames, seen, *, observe_outcome=None, pending_command=None):
    """Keep this capture alive until fresh feedback confirms stop or fails."""
    builder = WorldBuilder()
    recovery = world = frame = None
    sequence = None
    anchor_game = anchor_mono = None
    started = time.monotonic()
    def stop_requested():
        return operator_stop(raw_io)
    try:
        while time.monotonic()-started <= plan['recovery_seconds']:
            if (SOURCE/'pause.json').exists():
                raise ValueError('probe stopped before stop recovery could be confirmed')
            current = read(SOURCE/'snapshot.json')
            if not current:
                raise ValueError('current stop-recovery observation unavailable')
            validate_frame(current, capture, context, require_stopped=False)
            if current['sequence'] != sequence:
                frame = current
                world = builder.build(frame)
                sequence = world.sequence
                anchor_mono = time.monotonic()
                anchor_game = world.game_clock+world.age_seconds
                identity = (*context, sequence)
                if identity not in seen:
                    seen.add(identity); frames.write(json.dumps(frame, ensure_ascii=False)+'\n'); frames.flush()
                if recovery is None:
                    recovery = StopRecovery.from_observation(world, frame, authorized=plan['stop_recovery_authorized'],
                        now_game=anchor_game, now_monotonic=anchor_mono, stop_requested=stop_requested,
                        remaining_capture_wall_seconds=plan['capture_limits']['wall_seconds']-
                            frame['probe_sampling']['capture_elapsed_wall_seconds']-world.age_seconds,
                        duration_seconds=plan['recovery_seconds'], max_key_inputs=plan['max_recovery_inputs'],pending_command=pending_command)
                if observe_outcome is not None:
                    try:observe_outcome(world,frame,anchor_game)
                    except Exception as error:emit({'kind':'recovery_shot_feedback_unavailable','error':str(error)})
                status = recovery.step(world, frame, raw_io, now_game=anchor_game, now_monotonic=anchor_mono)
                emit({'kind':'stop_recovery_observation', 'sequence':sequence, 'speed_knots':world.speed_knots,
                      'telegraph':world.telegraph, 'rudder_command':world.rudder_command,
                      'rudder_radians':world.rudder_radians, 'state':status['state'],
                      'reserved_key_inputs':status['reserved_key_inputs']})
                if status['stopped_observed']:
                    return status, frame
            else:
                mono = time.monotonic()
                recovery.step(world, frame, raw_io, now_game=anchor_game+mono-anchor_mono, now_monotonic=mono)
            time.sleep(.04)
        raise TimeoutError('stop-recovery duration exhausted')
    except Exception as error:
        status = recovery.status() if recovery else {'state':'failed','stopped_observed':False}
        status.update(state='failed',stopped_observed=False,failure=str(error))
        return status, frame


def shutdown_secondary(raw_io,capture,context,plan,emit,frames,seen):
    """Disable automatic secondary fire before braking; at most one P pulse."""
    builder=WorldBuilder(); shutdown=world=frame=None; sequence=None
    started=time.monotonic(); anchor_game=anchor_mono=None; last_emitted_sequence=None
    def stop_requested():
        return operator_stop(raw_io)
    try:
        while time.monotonic()-started<=plan['secondary_shutdown_seconds']:
            if (SOURCE/'pause.json').exists():raise ValueError('probe stopped before secondary disable was confirmed')
            current=read(SOURCE/'snapshot.json')
            if not current:raise ValueError('secondary shutdown observation unavailable')
            validate_frame(current,capture,context,require_stopped=False)
            if current['sequence']!=sequence:
                frame=current;world=builder.build(frame);sequence=world.sequence
                anchor_mono=time.monotonic();anchor_game=world.game_clock+world.age_seconds
                identity=(*context,sequence)
                if identity not in seen:
                    seen.add(identity);frames.write(json.dumps(frame,ensure_ascii=False)+'\n');frames.flush()
                if shutdown is None:
                    shutdown=SecondaryShutdown(world,frame,authorized=plan['secondary_shutdown_authorized'],
                        now_game=anchor_game,now_monotonic=anchor_mono,stop_requested=stop_requested,
                        remaining_capture_wall_seconds=plan['capture_limits']['wall_seconds']-
                            frame['probe_sampling']['capture_elapsed_wall_seconds']-world.age_seconds,
                        duration_seconds=plan['secondary_shutdown_seconds'],clock=time.monotonic)
            mono=time.monotonic()
            status=shutdown.step(world,frame,raw_io,now_game=anchor_game+mono-anchor_mono,now_monotonic=mono)
            if sequence!=last_emitted_sequence:
                emit({'kind':'secondary_shutdown_observation','sequence':sequence,**status})
                last_emitted_sequence=sequence
            if status['disabled_observed']:return status,frame
            if status['state']=='failed':return status,frame
            time.sleep(.04)
        raise TimeoutError('secondary shutdown duration exhausted')
    except Exception as error:
        status=shutdown.status() if shutdown else {'state':'failed','disabled_observed':False}
        status.update(state='failed',disabled_observed=False,failure=str(error))
        return status,frame


def observe_training_terminal(capture,context,plan,known_world):
    """Recognize only a matched inactive-battle receipt, never infer victory."""
    if context is None or known_world is None:return None,None
    frame=read(SOURCE/'snapshot.json');status=read(SOURCE/'paused-status.json');pause=read(SOURCE/'pause.json')
    if not frame or not status or not pause:return None,frame
    try:
        now_utc=datetime.now(timezone.utc)
        world=WorldBuilder().build(frame,now_utc)
        # Probe configure_capture omits this default in its bounded receipt.
        # Preserve every quota and non-default field rather than using the
        # receipt's own limits as the authority for this comparison.
        limits=dict(plan['capture_limits'])
        if limits.get('start_when')=='battle_active':limits.pop('start_when')
        result=classify_bound_battle_end(status,pause,frame,world,capture_id=capture,context=context,
            limits=limits,build=plan['build'],own_entity_id=known_world.own_id,
            own_parameter_id=(plan.get('battle_identity') or {}).get('own_parameter_id',4074714928),
            map_name=(plan.get('battle_binding') or {}).get('mapName',MAP_NAME),
            now_utc=now_utc,profile=plan.get('training_profile',SHORT),battle_binding=plan.get('battle_binding'))
    except Exception as error:
        return {'recognized':False,'state':'not_confirmed','reasons':['terminal evidence unavailable: '+str(error)]},frame
    if result['recognized']:
        result['probe_receipts']={'paused_status':status,'pause_record':pause}
    return result,frame


def finalize_terminal_fire_feedback(actor, weapons, terminal, frame, emit):
    """Read-only terminal collection; never delay/authorize gameplay cleanup."""
    if actor is None or getattr(actor,'active_shot',None) is None:return None
    try:
        world=WorldBuilder().build(frame,datetime.now(timezone.utc))
        finalize_many=getattr(actor,'finalize_terminal_observations',None)
        if callable(finalize_many):
            outcomes=finalize_many(world,frame,decode_main_ui(frame,weapons.ui_schema),terminal)
        else:
            outcome=actor.finalize_terminal_observation(world,frame,decode_main_ui(frame,weapons.ui_schema),terminal)
            outcomes=[outcome] if outcome else []
        for event in actor.drain_events():emit(event)
        return {'state':'terminal_shot_outcome_recorded','shot_number':outcomes[0]['number'],
                'shot_numbers':[outcome['number'] for outcome in outcomes],
                'outcome_truncated_by_battle_end':all(outcome['outcome_truncated_by_battle_end'] for outcome in outcomes),
                'terminal_frame_sequence':world.sequence,'input_sent':False} if outcomes else None
    except Exception as error:
        report={'state':'terminal_shot_feedback_unavailable','reason':str(error),'input_sent':False}
        emit({'kind':'terminal_shot_feedback_unavailable',**report})
        return report


def initial_secondary_state(marker, *, destroyer, enabled, formal):
    """A hull without a battery can never supply an on/off receipt."""
    if destroyer:
        if enabled or marker.get('secondary_not_applicable') is not True:
            raise ValueError('destroyer HUD must confirm no secondary battery')
        return False,False
    restore=formal and enabled and marker.get('secondary_restore_pending') is True
    expected=enabled and not restore
    if marker.get('secondary_on_observed' if expected else 'secondary_off_observed') is not True:
        raise ValueError('observed initial secondary state required')
    return restore,expected


def combat_stack(plan,formal):
    """Resolve once per battle. Equipment, ammunition and abilities stay per hull."""
    surface=(DirectorTrainingBridge,CombatLoop,CombatRuntime)
    if not formal:return surface
    from wows_autopilot.ship_roles import combat_profile,validate_combat_profile
    parameter=plan['battle_identity']['own_parameter_id']
    profile=plan.get('combat_profile',combat_profile(parameter))
    role=validate_combat_profile(parameter,profile)
    if role.solver=='knife_destroyer':
        from wows_autopilot.knife_director import KnifeDirector
        from wows_autopilot.knife_runtime import KnifeRuntime
        return KnifeDirector, CombatLoop, KnifeRuntime
    choices={'secondary_surface':surface,'open_water_gunnery':surface}
    if role.solver not in choices:raise ValueError('unsupported combat solver')
    return choices[role.solver]


def main(argv=None,*,battle_mode='training',plan_path=None,contact_ticket=None):
    if battle_mode not in ('training','asymmetric'):raise ValueError('explicit known execution mode required')
    formal=battle_mode=='asymmetric'
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--seconds', type=int, default=45)
    parser.add_argument('--shots', type=int, default=0)
    parser.add_argument('--fire-mode', choices=('single', 'salvo'), default='single')
    parser.add_argument('--navigation', action='store_true')
    parser.add_argument('--helm-only',action='store_true',help='short training run with independent navigation inputs only')
    parser.add_argument('--proxy-terrain', action='store_true', help='WP14: disable the exact shoreline field (diagnostic only)')
    parser.add_argument('--secondary', action='store_true')
    parser.add_argument('--torpedo-cycle-trial',action='store_true',
                        help='one training engagement with at most two HUD-confirmed launcher clicks')
    parser.add_argument('--torpedo-slot-trial',action='store_true',
                        help='exercise one scoped weapon-slot round trip in a training battle')
    parser.add_argument('--consumables', action='store_true')
    parser.add_argument('--full-battle', action='store_true')
    parser.add_argument('--wait-seconds', type=int, default=300)
    args = parser.parse_args(argv)
    if formal and args.proxy_terrain:
        raise ValueError('formal navigation requires the verified shoreline field')
    if args.helm_only and (formal or not args.navigation or args.shots or args.secondary or args.consumables
                           or args.full_battle or args.torpedo_cycle_trial or args.torpedo_slot_trial):
        raise ValueError('helm-only requires short navigation training without any other inputs')
    # The bare slot round trip is a training calibration; the torpedo cycle (user 2026-12-13) may
    # also run in formal battles.
    if formal and args.torpedo_slot_trial and not args.torpedo_cycle_trial:raise ValueError('slot round-trip calibration requires a training battle')
    if args.torpedo_cycle_trial:
        args.torpedo_slot_trial=True
    if args.torpedo_slot_trial and args.proxy_terrain:raise ValueError('torpedo slot trial requires a bound water field')
    if formal and args.full_battle:raise ValueError('training full-battle flag cannot relabel a formal battle')
    training_profile_name=ASYMMETRIC if formal else FULL if args.full_battle else SHORT
    plan_path = Path(plan_path) if plan_path is not None else ROOT/('output/asymmetric-battle-live-plan.json' if formal else 'output/fire-control-live-trial-plan.json')
    plan = read(plan_path)
    formal_parameter=(plan.get('battle_identity') or {}).get('own_parameter_id') if formal else None
    caps=training_profile_limits(training_profile_name,parameter_id=formal_parameter)
    if (not args.execute or not 20 <= args.seconds <= (caps['max_duration_seconds'] if formal or args.full_battle else (120 if args.navigation else 60)) or
            not 0 <= args.shots <= (caps['max_fire_events'] if formal or args.full_battle else (3 if args.navigation else 2)) or not 1 <= args.wait_seconds <= 300):
        raise ValueError('explicit bounded director training execution required')
    fire_scope, hashes = validate_asymmetric_plan(plan,args) if formal else validate_plan(plan, args)
    knife=formal and (plan.get('combat_profile') or {}).get('solver')=='knife_destroyer'
    gunboat=formal and (plan.get('combat_profile') or {}).get('solver')=='open_water_gunnery'
    mode_keys=min(args.shots,plan.get('max_main_mode_keys',0)) if gunboat and args.fire_mode=='salvo' else 0
    if gunboat and not args.shots:args.torpedo_slot_trial=args.torpedo_cycle_trial=False
    if knife and not args.torpedo_cycle_trial:
        raise ValueError('knife duty requires enabled torpedo control')
    plan_hash = sha(plan_path)
    map_data = validate_bound_plan(plan,args) if formal else ocean_public_map()
    if formal and args.torpedo_cycle_trial:
        from wows_autopilot.fleet_weapons import battery
        if not battery(plan['battle_identity']['own_parameter_id'])['torpedo']:
            args.torpedo_slot_trial=args.torpedo_cycle_trial=False
    map_name=map_data['mapName'];scenario=plan['battle_binding']['scenario'] if formal else 'ST_Test'
    capture = plan['capture_id']
    folder = ROOT/'evidence/telemetry/trials'/capture
    folder.mkdir(parents=True, exist_ok=True)
    paths = {key: folder/name for key, name in (('events', 'director-training.jsonl'),
        ('frames', 'director-frames.jsonl'), ('projections', 'director-projections.jsonl'),
        ('summary', 'director-training-summary.json'),('sandbox',REPLAY_NAMES[0]))}
    if any(path.exists() for path in paths.values()) or any((folder/name).exists() for name in REPLAY_NAMES):
        raise ValueError('director capture already attempted; never renew its budgets')
    archive_inputs=list(hashes)+['output/live-motion-profile.json','output/tactical-ship-catalog.json','output/live-expanded-ship-catalog.json',
        'output/board-planner-input.json','output/schlieffen-secondary-mounts.json','output/shiptool-schlieffen-reference.json',
        'output/wide-camera-response-calibration.json','output/camera-response-calibration.json',
        'output/scope-camera-response-reference.json',
        'sandbox/TelemetryProbe/Main.py','output/asymmetric-battle-fields.json' if formal else 'output/director-training-fields.json',
        'assets/battle-status.html','tools/serve_battle_status.py','tools/build_sandbox_replay.py',
        'output/map-catalog.json','output/map-scale-validation.json','assets/maps/13699633/visualization-ui-bindings.json',
        'assets/maps/13699633/static-map-dimensions.json']
    for pattern in ('assets/parameters/13699633/*.json','assets/ui/13699633/*.json','assets/armor/13699633/*.json'):
        archive_inputs.extend(path.relative_to(ROOT).as_posix() for path in ROOT.glob(pattern))
    map_folder=(Path((plan.get('public_map_report') or {}).get('image',{}).get('relative_path','')).parent if formal else Path('assets/maps/13699633/00_CO_ocean'))
    if formal and (not map_folder.as_posix().startswith('assets/maps/'+client_profile.build()+'/') or '..' in map_folder.parts):
        raise ValueError('source-bound formal map asset folder required')
    resources=client_profile.data_root(ROOT) if formal else ROOT
    if resources!=ROOT:
        archive_inputs.extend([client_profile.ACTIVE,(resources/'verified.json').relative_to(ROOT).as_posix()])
        for prefix in ('output/*.json','assets/fleet/*.json','assets/maps/*/*.json','assets/parameters/*/*.json'):
            archive_inputs.extend(p.relative_to(ROOT).as_posix() for p in resources.glob(prefix))
    archive_inputs.extend(path.relative_to(ROOT).as_posix() for path in (resources/map_folder).glob('*') if path.is_file())
    archive_sources=snapshot_sources(ROOT,folder,archive_inputs)
    if any(archive_sources[name]['sha256']!=value for name,value in hashes.items()):
        raise ValueError('runtime sources changed while creating battle archive')
    installed_probe_archive=snapshot_installed_probe(SOURCE,folder,plan)
    budget_path = folder/'main-shot-budget.json'
    if (folder/'main-shot-budget.jsonl').exists():raise ValueError('capture already has gunboat reservations')
    rapid_journal=None
    if gunboat and fire_scope['maximum_events']>200:
        from wows_autopilot.fire_budget import GunboatReservations
        rapid_journal=GunboatReservations(folder,plan,args.shots,args.fire_mode)
    ledger = read(budget_path) if budget_path.exists() else {'reservations': []}
    if (not isinstance(ledger, dict) or not isinstance(ledger.get('reservations'), list) or
            len(ledger['reservations'])+args.shots > fire_scope['maximum_events'] or
            reserved_clicks(ledger)+fire_scope['requested_clicks'] > fire_scope['maximum_clicks']):
        raise ValueError('capture main-fire budget exhausted or invalid')
    binding = WindowBinding(**read(ROOT/'evidence/live-window.json'))
    if (Path(binding.executable) != game_executable() or
            min(binding.width,binding.height)<=0 or binding.dpi is None or
            binding.coordinate_space!='physical_client_pixels'):
        raise ValueError('reviewed game executable and physical client/DPI binding required')
    if formal and any(getattr(binding,key)!=plan['battle_identity'].get(key) for key in ('hwnd','pid','executable')):
        raise ValueError('formal bound game window changed')
    raw_io = BoundedInput(Win32Backend(binding, stop_on_escape=not (formal or args.full_battle)), independent_pulses=formal or args.torpedo_slot_trial or args.helm_only)
    if formal:
        from wows_autopilot.battle_keys import BattleKeys
        raw_io.battle_keys=BattleKeys(plan.get('control_preflight'),plan['battle_identity']['own_parameter_id'])
    viewport=ViewportRefresh(binding,capture) if formal else None
    raw_io.backend.watch_viewport=bool(viewport)
    if formal and args.secondary:
        from wows_autopilot.marker_feedback import MarkerFeedback
        raw_io.marker_feedback_factory=lambda gate,target:MarkerFeedback(SOURCE/'marker-live.json',capture,gate,target)
    motion_bundle = None
    runtime = provider = scope = gate = actor = io = None
    sight_deltas=SightDeltas()
    context = None
    last_frame = None
    seen = set()
    seen_projections = set()
    decision_keys = set()
    input_event_cursor = 0
    failure = None
    completion = 'waiting_hud'
    begin = time.monotonic()
    active_start = None
    restore_secondary=False
    restore_sent=None
    initial_hud_capture_elapsed_seconds = None
    pause_written = False
    stale_observation=False
    focus_wait=False
    recovery_report = None
    secondary_shutdown_report = None
    terminal_report = None
    transition_guard = None
    transition_builder = WorldBuilder()
    transition_world = None
    transition_identity = None
    transition_anchor_mono = None
    lifecycle_hold = False
    operator_control = None
    operator_hold = False
    operator_epoch = 0
    manual_through = -1
    terminal_pair_wait_started = None
    training_exit_required = False
    unfinished_battle_takeover_required = False
    terminal_fire_feedback = None
    last_hud_wait = None
    (folder/'director-plan.json').write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding='utf-8')
    (folder/('director-public-map.json' if formal else 'director-ocean-public-map.json')).write_text(json.dumps(map_data, ensure_ascii=False, indent=2), encoding='utf-8')
    if formal:(folder/'public-map-evidence.json').write_text(json.dumps(plan['public_map_report'],ensure_ascii=False,indent=2),encoding='utf8')
    with (paths['events'].open('x', encoding='utf-8') as events,
          paths['frames'].open('x', encoding='utf-8') as frames,
          paths['projections'].open('x', encoding='utf-8') as projections,
          SandboxReplayWriter(paths['sandbox'],recorder=recorder_identity(
              ROOT,SOURCE.parent/'AutoTask'/'auto-task.json',Path(binding.executable).parents[3]/'profile')) as sandbox_log):
        display_dimensions={'build':client_profile.build() if formal else client_profile.SCHEMA_BUILD,'map':map_name,'scenario':scenario,
            'width_km':map_data['widthKm'],'height_km':map_data['heightKm'],
            'source':map_data.get('source','declared Ocean training arena')}
        display_state={};sandbox_display=BattleSandbox();display_operations=[];display_builder=WorldBuilder(
            map_dimensions=display_dimensions,static_maps=load_default_static_maps())
        if formal:
            from wows_autopilot.capture_zones import LiveZones
            sandbox_display.live_zones=LiveZones(Path(binding.executable).parents[3]/'replays')
            reservation=port_reservation_summary(folder,capture)
            if reservation:display_operations.append(reservation)
        pending_ui_receipts=[]
        received_fire = ReceivedFire(capture)
        def collect_fire_review(world, *, frame=None, final=False, reconcile=False):
            # Passive evidence is consumed once, including the worker's
            # final batch. Never copy these packets into a JS decision.
            try:
                if frame is not None:
                    received_fire.observe(frame)
                if reconcile:
                    received_fire.finish(SOURCE/('journal-'+capture+'-full.jsonl'))
                display_state['received_fire'] = received_fire.take(final)
            except Exception as error:
                display_state['received_fire'] = dict(state='unavailable',events=[],reason=type(error).__name__)
            watch=getattr(provider,'fire_watch',None)
            previous=display_state.pop('fire_watch',None)
            problem=getattr(provider,'fire_watch_error',None)
            if problem:
                display_state['fire_watch']=dict(state='unavailable',reason=problem)
            elif watch is not None and world is not None:
                try:
                    view=watch.take(world)
                    if final:
                        view=dict(view,state='ended',nearby=[])
                    display_state['fire_watch']=view
                except Exception as error:
                    display_state['fire_watch']=dict(state='unavailable',reason=type(error).__name__)
            elif previous and final:
                display_state['fire_watch']=dict(state='ended',events=[])

        def record_sandbox(world,frame,*,force=False):
            decision=runtime.decision if runtime is not None and runtime.decision else {}
            proposal=(decision.get('foundation') or {}).get('proposal') or {}
            preview_visible=current_heading_forecast(proposal,world,decision) is not None
            previous_visible=any(p.get('label')=='planned_heading' for p in
                                 (display_state.get('sandbox') or {}).get('predicted_paths',[]))
            nav=decision.get('navigation') or {}
            valid=nav.get('latest_execution_validation') or {}
            hold_visible=bool(nav.get('confirmed_hold_forecast') and valid.get('source_sequence')==world.sequence
                              and valid.get('allowed') is False and any(s.own and s.alive for s in world.ships))
            previous_hold=any(p.get('label')=='confirmed_control_hold' for p in
                              (display_state.get('sandbox') or {}).get('predicted_paths',[]))
            sent=nav.get('sent_step_forecast') or {}
            sent_visible=sent.get('source_frame')==world.sequence and any(s.own and s.alive for s in world.ships)
            if sent_visible:preview_visible=False
            previous_sent=any(p.get('label')=='sent_rudder_step' for p in
                              (display_state.get('sandbox') or {}).get('predicted_paths',[]))
            sample,new_seed=sandbox_motion_sample(runtime,world,display_state)
            if (not force and not new_seed and display_state.get('source_frame')==world.sequence and not display_operations and
                    previous_visible==preview_visible and previous_hold==hold_visible and previous_sent==sent_visible and
                    (display_state.get('decision_source') or {}).get('sourceSequence')==proposal.get('sourceSequence')):return
            display_state.update(sandbox_display.update(capture,proposal,world,frame,decision,
                reload_view=getattr(runtime,'reload_status',None),secondary_range_km=None if formal else 12.5))
            # Retain only the matching, pre-action sample for exact motion replay.
            # A final status can be published after the world has moved on.
            if sample is not None:
                family=getattr(getattr(runtime,'controller',None),'fleet_models',None)
                model=family.for_world(world)[0] if family is not None else None
                recipe=getattr(model,'replay_recipe',None)
                display_state['motion_seed']=dict(sequence=sample.sequence,clock=sample.game_clock,
                    initial=vars(sample.state).copy(),controls=vars(sample.controls).copy(),
                    marker_step_deg=sample.marker_step_deg,sampled_speed_delta=sample.sampled_speed_delta,
                    sampled_power_delta=sample.sampled_power_delta,residual_power_delta=sample.residual_power_delta,
                    jammed_axes=sorted(getattr(world,'jammed_axes',None) or []),
                    profile_sha256=(recipe or motion_bundle.get('identity') or {}).get('candidate_sha256'))
                if recipe:
                    display_state['motion_seed']['motion_recipe']=recipe
                if getattr(model,'rejected_channels',()):
                    display_state['motion_seed']['rejected_channels']=list(model.rejected_channels)
            else:
                display_state.pop('motion_seed',None)
            display_state['loadout_status'] = getattr(getattr(runtime, 'controller', None), 'loadout_status', None)
            display_state['decision_totals']={'accepted':getattr(runtime,'accepted_decisions',0),
                                              'viewport_discarded':getattr(runtime,'viewport_discarded_jobs',0),
                                              'expired':getattr(runtime,'discarded_decisions',0)}
            display_state['frame_timing']=dict(getattr(runtime,'frame_timing',{}))
            display_state['input_handoff']=getattr(runtime,'input_handoff',None)
            display_state['operator_control']=operator_control.receipt() if operator_control is not None else None
            display_state['operations']=display_operations+pending_ui_receipts
            display_operations.clear();pending_ui_receipts.clear()
            collect_fire_review(world,frame=frame)
            sight_deltas.write(sandbox_log,display_state)
            try:publish_status(ROOT/'output/live-battle-status.json',display_state)
            except OSError:pass
        def emit(event):
            events.write(json.dumps(event, ensure_ascii=False)+'\n')
            events.flush()
            if event.get('kind')=='runtime_error_recovered':
                accepted=getattr(runtime,'accepted_decisions',0)
                report_runtime_failure(event,capture,accepted)
                display_state['last_runtime_issue']={k:event.get(k) for k in ('type','streak','total','source_frame')}
                display_state['last_runtime_issue']['accepted']=accepted
            if event.get('kind')=='viewport_projection_review':
                display_operations.append(dict(event))
            if (event.get('kind') in ('scope_confirmation_gap','target_lock_deferred','scope_alignment','main_shell_status',
                                      'main_shell_recovery','departure_activation','helm_activation',
                                      'operator_navigation_restored','operator_view_restored') or
                    (event.get('kind')=='acquisition' and event.get('route') in
                     ('scope_outside','wide_reacquire_centered','zoom_in_after_wide_trajectory',
                      'zoom_in','zoom_out'))):
                display_operations.append(dict(event))
            if event.get('kind') in ('viewport_suspended','viewport_rebound','viewport_mapping_verified',
                                     'projection_viewport_mismatch'):
                display_operations.append({k:v for k,v in event.items() if k in (
                    'kind','part','source_frame','generation','width','height','dpi','stage_width_ui',
                    'stage_height_ui','client_width_px','client_height_px','logical_size_rounded')})
            if event.get('kind') in ('tactical_result_expired','tactical_worker_timeout','waiting_for_fresh_order','navigation_check_expired','full_observation_wait','full_observation_resumed'):
                display_operations.append({k:event[k] for k in ('kind','source_frame','observed_frame','stage',
                    'age_ms','reason','consecutive','timing') if k in event})
            if event.get('kind')=='map_projection_calibration_verified':
                display_builder.accept_map_projection_calibration(event['calibration'])
            if event.get('kind') in ('support_acknowledgment','torpedo_slot_trial','torpedo_cycle',
                                     'shot_input_deferred','shot_input_deferred_for_focus','shot_input_failed'):
                # Do not trigger a new publication or serialize per-frame solutions.
                summary=compact_ui_receipt(event)
                if summary is not None:
                    pending_ui_receipts.append(summary)
                    if len(pending_ui_receipts)>16:del pending_ui_receipts[:-16]
            elif event.get('kind') in ('knife_view','knife_release_pending','knife_reload_confirmed',
                                       'knife_ack_unresolved','knife_all_spent','knife_rearmed','depth_charge_ack',
                                       'depth_charge_rejected',
                                       'consumable_binding_change','main_ready_without_reload'):
                display_operations.append(dict(event))
            elif event.get('kind')=='scoped_input':
                receipt=event.get('receipt') or {}
                if receipt.get('kind')!='camera_mouse':
                    display_operations.append(dict(receipt))
            elif event.get('kind')=='release_check' and event.get('game_visibility'):
                display_state['latest_visibility_check']={'at':event.get('at'),'geometry':event['game_visibility'],
                    'aim_error':event.get('aim_error_ui_pixels'),'ray_error':event.get('hoop_ray_error_ui_pixels'),
                    'battery':event.get('battery_readiness'),'motion_change_m':event.get('motion_offset_change_game_m'),
                    'aim_part':event.get('aim_part'),
                    'holds':[k for k,v in event.get('conditions',{}).items() if not v]}
            elif event.get('kind') in ('shot_input','shot_outcome','camera_phase','reload_view_cycle_started','reload_view_preaim_window'):
                display_operations.append({k:event.get(k) for k in ('kind','number','target_id','phase','game_clock',
                    'input_game_clock','minimum_ready_guns','input_inserted','observed_hp_loss','pure_main_damage_established',
                    'signed_error_ui','aim_height_m','ammo_id','ammo_type','aim_longitudinal_m','impact_aspect_degrees',
                    'feedback_observed_game_clock','feedback_source_frame','terminal_game_clock','outcome_truncated_by_battle_end',
                    'ribbon_events','remaining_seconds','reason','aim_part','flight_time_s')})
                if event['kind']=='camera_phase':
                    display_operations[-1].update({k:event[k] for k in
                        ('verified_lock','in_view','scoped','marker') if k in event})
                if event.get('kind')=='shot_outcome':
                    display_operations[-1]['reload_transition_verified']=event.get('reload_transition_verified')
                    if event.get('timed_salvo'):
                        display_operations[-1]['reload_guns_observed']=event.get('reload_guns_observed')
                if event.get('kind')=='shot_input' and event.get('timed_salvo'):
                    # Keep the predicted zero and actual press times separate
                    # from the later per-gun reset acknowledgement.
                    display_operations[-1].update(timed_salvo=event['timed_salvo'],
                        input_press_checks=event.get('input_press_checks'))
                if event.get('kind')=='shot_input':
                  try:
                    # Compact aim solution for review: aim point height and the predicted impact pose.
                    # Display only: a malformed record never reaches gameplay.
                    pose=((event.get('impact_selection') or {}).get('impact_pose')) or {}
                    height=event.get('aim_height_m')
                    display_operations[-1].update(aim_height_m=round(height,2) if isinstance(height,(int,float)) else None,
                        impact_range_km=round(pose['range_km'],2) if isinstance(pose.get('range_km'),(int,float)) else None,
                        impact_aspect_deg=round(pose['aspect_degrees'],1) if isinstance(pose.get('aspect_degrees'),(int,float)) else None,
                        exposed_end=pose.get('exposed_end'),
                        impact_center_km=[round(v,3) for v in pose['target_center_km']] if isinstance(pose.get('target_center_km'),list) else None,
                        impact_heading_deg=round(math.degrees(pose['heading_radians'])%360,1) if isinstance(pose.get('heading_radians'),(int,float)) else None)
                  except (TypeError,ValueError,KeyError,AttributeError):pass
            if len(display_operations)>50:del display_operations[:-50]
            try:
                if event.get('kind') in ('director_training_finished','director_training_failure','training_battle_inactive'):
                    if event.get('error'):display_state['failure_reason']=event['error']
                    display_state.update(capture_id=capture,state='ended',
                        completion=event.get('completion',event.get('error',event.get('state'))),
                        updated_utc=datetime.now(timezone.utc).isoformat(),display_only=True)
                    display_state['operations']=display_operations+pending_ui_receipts
                    display_operations.clear();pending_ui_receipts.clear()
                    collect_fire_review(getattr(runtime,'world',None),final=True,
                                        reconcile=event['kind']=='director_training_finished' and
                                        (bool(terminal_report) or event.get('completion')=='own_ship_destroyed'))
                    publish_status(ROOT/'output/live-battle-status.json',display_state)
                    sight_deltas.write(sandbox_log,display_state)
            except (OSError,ValueError,TypeError,AttributeError,StopIteration):
                # Display failure never owns or delays a gameplay command.
                pass
        def record_terminal(report,frame):
            nonlocal terminal_fire_feedback
            identity=(frame['session'],frame['battle_serial'],frame['sequence'])
            if identity not in seen:
                seen.add(identity);frames.write(json.dumps(frame,ensure_ascii=False)+'\n');frames.flush()
            (folder/'terminal-frame.json').write_text(json.dumps(frame,ensure_ascii=False),encoding='utf8')
            (folder/'terminal-receipts.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
            feedback=finalize_terminal_fire_feedback(actor,weapons,report,frame,emit)
            if feedback is not None:terminal_fire_feedback=feedback
            try:record_sandbox(WorldBuilder(map_dimensions=display_dimensions).build(frame,datetime.now(timezone.utc)),frame,force=True)
            except (ValueError,TypeError,AttributeError,StopIteration):pass
            emit({'kind':'training_battle_inactive',**report})
        try:
            # Build static ship/weapon models and start the pure decision worker
            # while still waiting for battle. HUD readiness must not then pay
            # this initialization cost before the first helm command.
            main_range=(plan['initial_weapon_range_observation']['main_range_km'] if formal else 16)
            formal_ui=None
            if formal:
                from wows_autopilot.asymmetric_battle_plan import BoundAsymmetricWeaponUI
                formal_ui=BoundAsymmetricWeaponUI(plan)
            if knife and not args.shots:
                weapons=actor=acquisition=None
            else:
                weapons, actor, acquisition = load_main_pipeline(ROOT, max_shots=args.shots, max_engagement_range_km=main_range,
                    minimum_ready_guns=plan['minimum_ready_guns'], minimum_shot_gap=0, require_fast_weapon=True,
                    exclusive_main_view=True,formal_ui=formal_ui,contact_ticket=contact_ticket)
                if hasattr(getattr(actor,'core',None),'sight_deltas'):
                    actor.core.sight_deltas=sight_deltas
            fleet_models=None
            if formal:
                from wows_autopilot.fleet_motion import FleetModels, KnifeModels
                from wows_autopilot.fleet_weapons import reload_validation
                fleet_models=(KnifeModels if knife else FleetModels)(plan['motion_loadout'],ROOT)
                motion_profile=fleet_models.profile()
                shared_motion,motion_bundle=fleet_models.for_world(None)
            else:
                motion_profile=read(ROOT/'output/live-motion-profile.json')
                shared_motion,motion_bundle=load_shared_motion(ROOT,motion_profile)
            if formal and not isinstance(plan.get('public_map_report'),dict):
                raise ValueError('verified navigation report required before formal planning')
            provider_type,controller_type,runtime_type=combat_stack(plan,formal)
            provider = provider_type(ROOT, map_data, interval=1.0,use_live_weapon_ranges=formal,motion_bundle=motion_bundle,
                offline_terrain_report=plan['public_map_report'] if formal else None)
            provider.fleet_models=fleet_models
            if gunboat and args.torpedo_cycle_trial:
                from wows_autopilot.gunboat_encounter import CloseEncounters
                from wows_autopilot.knife_runtime import GunboatRuntime
                provider.close_encounters=CloseEncounters(fleet_models)
                provider.torpedo_posture_authorized=True
                runtime_type=GunboatRuntime
            if knife:
                provider.configure(fleet_models,support_fire=bool(args.shots))
                if args.consumables and plan.get('ship_depth_charge_ammo'):
                    provider.enable_depth_charges(plan['battle_binding'],plan['ship_depth_charge_ammo'])
            if formal and callable(getattr(provider,'observe_live_salvos',None)):
                from wows_autopilot.runtime_paths import game_root
                provider.observe_live_salvos(game_root()/'replays/temp.wowsreplay')
            emit({'kind':'static_execution_models_preloaded','gameplay_inputs':0,'motion_model':motion_bundle['identity']})
            while True:
                now = time.monotonic()
                if active_start is None and now-begin > args.wait_seconds:
                    raise TimeoutError('bounded wait for matching observed HUD expired')
                observed_binding=binding
                resized=False
                foreground_missing=False
                try:raw_io.check()
                except ViewportChanged as change:
                    if viewport is None:raise
                    observed_binding=change.candidate
                    resized=True
                except InputFocusUnavailable:
                    if viewport is not None:viewport.reset_candidate()
                    if not focus_wait:
                        if runtime is not None:runtime.suspend_inputs(io,'waiting for game focus')
                        emit({'kind':'input_focus_wait'})
                    focus_wait=foreground_missing=True
                    if not (SOURCE/'pause.json').exists():
                        stop=stop_reason(raw_io,calibration=not (formal or args.full_battle))
                        if stop:
                            raw_io.stop()
                            raise ValueError(stop)
                        if active_start is not None and now-active_start>=args.seconds:
                            completion='asymmetric_limit_reached_unfinished' if formal else 'bounded_duration_complete'
                            break
                        time.sleep(.05);continue
                    # A final battle receipt can arrive during a move. Only
                    # the read-only terminal verification below may proceed.
                if focus_wait and not foreground_missing:
                    emit({'kind':'input_focus_resumed'});focus_wait=False
                stop=stop_reason(raw_io,calibration=not (formal or args.full_battle))
                if stop:
                    raw_io.stop()
                    raise ValueError(stop)
                paused_now=(SOURCE/'pause.json').exists()
                if foreground_missing and not paused_now:
                    time.sleep(.05);continue
                if paused_now:
                    pause_evidence={'pause_record':read(SOURCE/'pause.json'),
                        'paused_status':read(SOURCE/'paused-status.json')}
                    (folder/'probe-pause-observed.json').write_text(json.dumps(pause_evidence,ensure_ascii=False,indent=2),encoding='utf8')
                    candidate,terminal_frame=observe_training_terminal(capture,context,plan,runtime.world if runtime else None)
                    if candidate and candidate['recognized']:
                        terminal_report=candidate;completion='battle_inactive_outcome_unverified'
                        last_frame=terminal_frame
                        record_terminal(candidate,terminal_frame)
                        break
                    pause_record=read(SOURCE/'pause.json') or {}
                    if pause_record.get('reason')=='battle_not_active':
                        if terminal_pair_wait_started is None:terminal_pair_wait_started=now
                        if now-terminal_pair_wait_started<.25:
                            time.sleep(.01);continue
                    raise ValueError('probe stopped or persistent pause requested')
                if active_start is not None and now-active_start >= args.seconds:
                    completion = 'asymmetric_limit_reached_unfinished' if formal else 'full_battle_limit_reached_unfinished' if args.full_battle else 'bounded_duration_complete'
                    break
                frame = read(SOURCE/'snapshot.json')
                if not frame or (frame.get('probe_sampling', {}).get('capture_limits') or {}).get('id') != capture:
                    time.sleep(.05)
                    continue
                age=(datetime.now(timezone.utc)-datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)).total_seconds()
                if active_start is not None and age>.75:
                    if not stale_observation:
                        runtime.suspend_inputs(io,'waiting for fresh battle observation')
                        emit(dict(kind='full_observation_wait',source_frame=frame['sequence'],
                                  stage='observation',age_ms=round(age*1000,2),age_s=age))
                    stale_observation=True
                    time.sleep(.025);continue
                if stale_observation:
                    emit({'kind':'full_observation_resumed','source_frame':frame['sequence']})
                    stale_observation=False
                automatic_hud=None
                if active_start is None and plan.get('automatic_hud_start') is True:
                    automatic_hud=classify_hud_readiness(plan,frame,observed_binding,datetime.now(timezone.utc))
                    if not automatic_hud['ready']:
                        wait_key=(frame.get('sequence'),tuple(automatic_hud.get('reasons',[])))
                        if wait_key!=last_hud_wait:
                            last_hud_wait=wait_key
                            emit({'kind':'structured_hud_wait','source_sequence':frame.get('sequence'),
                                'reasons':automatic_hud.get('reasons',[])})
                        time.sleep(.05)
                        continue
                context = (validate_asymmetric_frame(frame,plan,context,now_utc=datetime.now(timezone.utc)) if formal else
                    validate_frame(frame, capture, context, require_stopped=active_start is None or not args.navigation))
                identity = (*context, frame['sequence'])
                if identity not in seen:
                    if sha(plan_path) != plan_hash:
                        raise ValueError('training plan changed during run')
                    display_world=display_builder.build(frame,datetime.now(timezone.utc))
                    if formal:
                        map_receipt=validate_navigation_map_binding(plan['public_map_report'],display_world,frame,
                            public_map=map_data,assets=sandbox_display.map_assets)
                        emit({'kind':'navigation_map_binding',**map_receipt})
                    seen.add(identity)
                    frames.write(json.dumps(frame, ensure_ascii=False)+'\n')
                    frames.flush()
                    last_frame = frame
                    record_sandbox(display_world,frame)
                if formal:
                    # The archive above keeps the unmodified native observation.
                    frame=raw_io.battle_keys.control_view(frame)
                if formal and bound_own_ship_destroyed(frame,plan):
                    completion='own_ship_destroyed'
                    emit({'kind':'own_ship_destroyed','source_frame':frame['sequence'],
                          'game_clock':frame['game_clock'],'own_entity_id':frame['own_ship']['uiId']})
                    break
                if viewport is not None:
                    was_pending=viewport.pending
                    status=viewport.observe(frame,observed_binding,changed=resized,age=age)
                    if not was_pending and viewport.pending:
                        if runtime is not None:runtime.invalidate_viewport(io)
                        else:raw_io.release_all()
                        emit(dict(kind='viewport_suspended',source_frame=frame['sequence']))
                    if status=='ready':
                        if runtime is not None and not runtime.drain_viewport_worker():
                            time.sleep(.01);continue
                        try:
                            rebound=raw_io.confirm_viewport(observed_binding)
                        except InputFocusUnavailable:
                            rebound=False
                        if not rebound:
                            viewport.reset_candidate()
                            time.sleep(.02);continue
                        binding=observed_binding
                        if runtime is not None:runtime.accept_viewport(binding,frame['sequence'])
                        viewport.commit()
                        emit(dict(kind='viewport_rebound',source_frame=frame['sequence'],
                                  generation=viewport.generation,width=binding.width,height=binding.height,dpi=binding.dpi))
                    elif status=='hold':
                        time.sleep(.02);continue
                if active_start is None:
                    marker=(automatic_hud['marker'] if automatic_hud is not None else
                        read(ROOT/('output/asymmetric-hud-ready.json' if formal else 'output/director-hud-ready.json')) or {})
                    if not (marker.get('observed_hud') is True and marker.get('capture_id') == capture and
                            marker.get('session') == context[0] and marker.get('battle_serial') == context[1] and
                            marker.get('hwnd') == binding.hwnd):
                        time.sleep(.05)
                        continue
                    restore_secondary,expected_secondary=initial_secondary_state(marker,
                        destroyer=knife or gunboat,enabled=args.secondary,formal=formal)
                    if args.secondary:
                        initial_secondary=decode_secondary_state(frame)
                        if initial_secondary.get('state')!='decoded_secondary_state' or initial_secondary.get('enabled') is not expected_secondary:
                            raise ValueError('fresh structured secondary state required')
                    elapsed = frame.get('probe_sampling', {}).get('capture_elapsed_wall_seconds')
                    if type(elapsed) not in (int, float) or plan['capture_limits']['wall_seconds']-elapsed < args.seconds+plan.get('recovery_seconds',0)+plan.get('secondary_shutdown_seconds',0)+5:
                        raise ValueError('insufficient remaining capture time for complete bounded run')
                    initial_hud_capture_elapsed_seconds=elapsed
                    actual_consumable_limits=plan.get('consumable_limits')
                    initial_consumables=None
                    if formal or args.full_battle and args.consumables:
                        initial_world=WorldBuilder(static_maps=load_default_static_maps()).build(frame,datetime.now(timezone.utc))
                        observed_limits,initial_consumables=observed_consumable_budget(initial_world,frame,training_profile_name,
                            enabled=args.consumables,battle_binding=plan.get('battle_binding') if formal else None)
                        actual_consumable_limits={k:min(plan['consumable_limits'][k],v) for k,v in observed_limits.items()}
                    active_start = time.monotonic()
                    scope = BoundedTrainingScope(capture_id=capture, session=context[0], battle_serial=context[1],
                        build=client_profile.build() if formal else client_profile.SCHEMA_BUILD, own_parameter_id=plan['battle_identity']['own_parameter_id'] if formal else 4074714928,
                        own_entity_id=frame['own_ship']['uiId'],
                        map_name=map_name, start_monotonic=active_start, duration_seconds=args.seconds,
                        allowed_actions=(() if args.helm_only else ('camera',))+ (('weapon_selection',) if args.torpedo_slot_trial else ()) +
                            (('main_he',) if formal and args.shots and
                              plan.get('combat_profile',{}).get('main_ammunition')=='HE' else ()) +
                            (('main_fire_mode',) if mode_keys else ()) +
                            (('torpedo_trial',) if args.torpedo_cycle_trial else ()) +
                            (('depth_charge',) if knife and provider.depth is not None else ()) +
                            (('navigation',) if args.navigation else ()) + (('fire',) if args.shots else ()) +
                            (('secondary_lock',) if args.secondary else ())+(('consumable',) if args.consumables and any((actual_consumable_limits or {}).values()) else ()),
                        fire_modes=(args.fire_mode,) if args.shots else (), max_navigation_inputs=plan['max_navigation_inputs'],
                        max_fire_events=args.shots, max_clicks=fire_scope['requested_clicks'],
                        max_secondary_locks=plan.get('max_secondary_locks',0),max_main_mode_keys=mode_keys,
                        consumable_limits=actual_consumable_limits,profile=training_profile_name,
                        capture_purpose=plan['capture_limits'].get('purpose'),battle_binding=plan.get('battle_binding') if formal else None)
                    gate = TrainingExecutionGate(scope)
                    if formal:
                        gate.battle_keys=raw_io.battle_keys
                        gate.battle_keys.observe(frame)
                        emit(dict(kind='controls_confirmed',source_frame=frame['sequence'],
                             bindings={k:b.key for k,b in gate.battle_keys.selected.items()}))
                    if args.navigation and not formal and not args.full_battle:
                        gate.navigation_cutoff = active_start + args.seconds - .5
                    io = gate.wrap(raw_io)
                    arena = {'build': client_profile.build() if formal else client_profile.SCHEMA_BUILD, 'map': map_name, 'scenario': scenario, 'width_km': map_data['widthKm'], 'height_km': map_data['heightKm']}
                    def navigation_validator(world, current_frame, motion, desired, torpedoes, now_game,*,confirmed_contact=False,parallel_helm=None,torpedo_program=None,ram_target=None):
                        current_model=fleet_models.for_world(world)[0] if fleet_models else shared_motion
                        return validate_navigation(world,current_frame,motion,desired,current_model.parameters,map_data,torpedoes,now_game,dynamics=current_model,confirmed_contact=confirmed_contact,parallel_helm=parallel_helm,
                            terrain_binding=getattr(provider,'field_binding',None),torpedo_program=torpedo_program,ram_target=ram_target)
                    def navigation_map_validator(world,current_frame):
                        return validate_navigation_map_binding(plan['public_map_report'],world,current_frame,
                            public_map=map_data,assets=sandbox_display.map_assets)
                    controller = controller_type(motion_profile, arena,
                        client_profile.index_path().parent, binding, lambda x, n: not .5 < x < map_data['widthKm']-.5 or not .5 < n < map_data['heightKm']-.5 or
                            any(math.hypot(x-map_data['widthKm']/2-c['x'],n-map_data['heightKm']/2-c['n'])<c['radiusKm']+.4 for c in map_data.get('obstacles',[])),
                        weapon_coordinator=weapons, main_executor=actor, decision_provider=provider, training_gate=gate,
                        navigation_validator=navigation_validator if args.navigation else None,use_live_weapon_ranges=formal,
                        navigation_map_validator=navigation_map_validator if formal else None,motion_model=shared_motion,require_motion_model=True,independent_controls=formal or args.torpedo_slot_trial or args.helm_only,
                        allowed_auxiliary_kinds=({'secondary_lock'} if args.secondary else set())|
                            ({'consumable'} if args.consumables else set()))
                    def reserve(shot):
                        lens=getattr(gate,'lens',None)
                        if lens and lens.trial:
                            shot['scope_trial']=dict(episode=lens.episode,subject=lens.subject,
                                desired=lens.request,level=lens.level,angle=lens.fov.get(lens.level),
                                proof=lens.proof,pattern=lens.pattern_index,
                                estimate_angle=(lens.geometry or {}).get('angle'))
                        entry={'run': 'director-asymmetric' if formal else 'director-training',
                            'number': shot.get('reservation_number',shot['number']), 'game_clock': shot['input_game_clock'],
                            'role':shot.get('experiment','normal'),
                            'fire_mode': shot['fire_mode'], 'requested_clicks': shot['requested_clicks'],
                            'strategy_source_sequence': gate.lease.source_sequence if gate.lease else None}
                        if rapid_journal is not None:return rapid_journal.reserve(entry)
                        return reserve_profiled_shot(budget_path, entry,
                            fire_scope['maximum_events'], maximum_clicks=fire_scope['maximum_clicks'],capture_id=capture,profile=training_profile_name)
                    runtime = runtime_type(controller, acquisition, capture, publish_projection_request, reserve,
                        reload_coverage=bool((formal or args.full_battle) and args.shots and args.fire_mode=='salvo'),
                        scope_contrast=bool(gunboat and os.environ.get('WOWS_SCOPE_CONTRAST')=='1'),
                        reload_unit_validation=None if knife and not args.shots else (reload_validation(motion_profile['ship_parameter_id'],ROOT)
                            if formal
                            else read(ROOT/'assets/ui/13699633/schlieffen-reload-seconds.json')),
                        allow_navigation=args.navigation, allow_auxiliary=args.secondary or args.consumables, allow_fire=bool(args.shots), fire_mode=args.fire_mode,
                        map_projection_calibration=plan.get('projection_map_calibration_enabled') is True,
                        require_viewport_binding=True,
                        allow_transient_view_return=formal and os.environ.get('WOWS_AUTO_TASK')=='1',
                        resume_reader=(lambda:read(folder/'resume-input.json')) if formal else None,
                        activation_guard=guest_activation_guard if formal else None)
                    # User 2026-12-13: a visible, clickable takeover badge and a configurable toggle between
                    # automatic and manual control. Display only; it sends no game input.
                    if formal or args.full_battle:
                        try:
                            from wows_autopilot.operator_control import OperatorControl
                            operator_control=OperatorControl(binding.hwnd,
                                binding_path=SOURCE.parent/'AutoTask'/'auto-task.json')
                            operator_control.observe_hud(frame,binding)
                            operator_control.start()
                            raw_io.operator_control=operator_control
                            emit({'kind':'operator_control_started','toggle_key':operator_control.receipt()['toggle_key']})
                        except Exception as error:
                            emit({'kind':'operator_control_unavailable','error':str(error)[:200]})
                    if restore_secondary:
                        emit(dict(kind='secondary_restore_pending',source_frame=frame['sequence']))
                        restore_sequence=frame['sequence']
                    transition_guard=BattleEndTransitionGuard(capture,context,max_hold_seconds=1.5)
                    terminal_view=TerminalView()
                    emit({'kind': 'director_training_started', 'context': context, 'hud_marker': marker,
                        'combat_profile':plan.get('combat_profile'),
                        'torpedo_mode_enabled':'torpedo_trial' in scope.allowed_actions,
                        'scope_budget': scope.budget, 'source_hashes': hashes,'battle_profile':training_profile_name,
                        'initial_hud_capture_elapsed_seconds':initial_hud_capture_elapsed_seconds,
                        'initial_consumable_observations':initial_consumables})
                    print(json.dumps({'state': 'director_training_started', 'capture_id': capture, 'seconds': args.seconds}), flush=True)
                    # Pipeline setup may consume a significant fraction of one
                    # sample. Fetch a new frame before the first runtime step.
                    continue
                if operator_control is not None:
                    operator_control.observe_hud(frame,binding)
                if (restore_secondary and frame['sequence']>restore_sequence and not operator_hold
                        and (not operator_control or operator_control.ownership()==(False,operator_epoch))):
                    # Use a second fresh, bound observation. A toggle is never
                    # retried on a delayed ACK; navigation continues independently.
                    latest=classify_hud_readiness(plan,frame,binding,datetime.now(timezone.utc))
                    if latest.get('ready'):
                        restore_secondary=False
                        if latest['marker'].get('secondary_restore_pending') and time.monotonic()-active_start<5:
                            restore_sent=frame['sequence']
                            try:raw_io.key_pulse('p')
                            except OperatorTakeover:continue
                            emit(dict(kind='secondary_restore_requested',source_frame=restore_sent))
                    elif time.monotonic()-active_start>=5:
                        restore_secondary=False
                if restore_sent is not None and frame['sequence']>restore_sent:
                    enabled=decode_secondary_state(frame).get('enabled') is True
                    if enabled or frame['sequence']>=restore_sent+4:
                        emit(dict(kind='secondary_restore_result',source_frame=frame['sequence'],enabled=enabled))
                        restore_sent=None
                try:
                    if transition_identity!=identity:
                        transition_world=transition_builder.build(frame,datetime.now(timezone.utc))
                        transition_identity=identity;transition_anchor_mono=time.monotonic()
                    transition_now=time.monotonic()
                    lifecycle=transition_guard.observe(transition_world,frame,
                        now_game=transition_world.game_clock+transition_world.age_seconds+transition_now-transition_anchor_mono,
                        now_monotonic=transition_now)
                    manual,epoch=operator_control.ownership() if operator_control is not None else (False,0)
                    if manual or epoch!=operator_epoch:
                        # A complete manual/auto pair between host iterations
                        # still invalidates the previous input epoch.
                        operator_epoch=epoch
                        # Manual control: keep observing and recording, send nothing.
                        if not operator_hold:
                            runtime.pause_for_operator(io)
                            emit({'kind':'operator_manual_control','source_frame':frame['sequence'],
                                  'game_clock':frame['game_clock']})
                            operator_hold=True
                            publish_status_frame=dict(display_state,operator_control=operator_control.receipt())
                            try:publish_status(ROOT/'output/live-battle-status.json',publish_status_frame)
                            except OSError:pass
                        manual_through=max(manual_through,frame['sequence'])
                        runtime.observe_own_motion(transition_world)
                        time.sleep(.01);continue
                    if operator_hold:
                        if not runtime.resume_from_operator(frame['sequence'],manual_through):
                            runtime.observe_own_motion(transition_world)
                            time.sleep(.01);continue
                        raw_io.operator_epoch=operator_epoch
                        emit({'kind':'operator_auto_control_resumed','source_frame':frame['sequence'],
                              'game_clock':frame['game_clock']})
                        operator_hold=False
                    if lifecycle['hold_inputs']:
                        runtime.observe_own_motion(transition_world)
                        if not lifecycle_hold:
                            runtime.suspend_inputs(io,'waiting for battle state after observed enemy death')
                            emit({'kind':'battle_end_transition_hold',**lifecycle})
                        lifecycle_hold=True
                        if formal:
                            terminal_view.observe(lifecycle,runtime,gate,io,transition_world,frame,
                                transition_world.game_clock+transition_world.age_seconds+transition_now-transition_anchor_mono,
                                transition_now,lambda: not (SOURCE/'pause.json').exists() and not operator_stop(raw_io),emit)
                            for event in gate.input_events[input_event_cursor:]:
                                emit({'kind': 'scoped_input', 'receipt': event})
                            input_event_cursor=len(gate.input_events)
                        time.sleep(.01);continue
                    if lifecycle_hold:
                        emit({'kind':'battle_end_transition_resumed',**lifecycle})
                        lifecycle_hold=False
                    packet = read(SOURCE/'projection-snapshot.json')
                    if packet and packet.get('capture_id') == capture:
                        projection_identity = (packet.get('session'), packet.get('battle_serial'), packet.get('projection_tick'))
                        if projection_identity not in seen_projections:
                            seen_projections.add(projection_identity)
                            projections.write(json.dumps(packet, ensure_ascii=False)+'\n')
                            projections.flush()
                    runtime.step(frame, packet, io)
                    for event in runtime.drain_events():
                        emit(event)
                    for event in gate.input_events[input_event_cursor:]:
                        emit({'kind': 'scoped_input', 'receipt': event})
                    input_event_cursor = len(gate.input_events)
                    record_sandbox(runtime.world,runtime.frame)
                    decision = runtime.decision
                    if decision and decision.get('training_lease'):
                        proposal = decision['foundation']['proposal']
                        key = (proposal['sourceSequence'], proposal['issuedAt'])
                        if key not in decision_keys:
                            decision_keys.add(key)
                            emit({'kind': 'director_strategy', 'observed_sequence': runtime.world.sequence,
                                'focus_id': decision['focus_id'], 'proposal': proposal,
                                'training_lease': decision['training_lease'],
                                'execution_acceptance':decision.get('execution_acceptance')})
                    spent=main_reservations(actor) if args.shots else 0
                    if not knife and (formal or args.full_battle) and args.shots and spent>=args.shots and actor.active_shot is None:
                        completion='asymmetric_fire_budget_exhausted_unfinished' if formal else 'full_battle_fire_budget_exhausted_unfinished'
                        emit({'kind':'full_battle_fire_budget_exhausted','reserved_fire_events':spent,
                              'complete_fire_input_events':sum(bool(s.get('input_sequence_complete')) for s in actor.shots),
                              'unfinished':True,'pending_shot_feedback':False,'victory_verified':False})
                        break
                    if args.shots and spent >= args.shots and actor.active_shot is None and not args.navigation:
                        completion = ('requested_shot_events_finished' if all(s.get('input_sequence_complete') for s in actor.shots)
                                      else 'fire_attempt_budget_consumed_with_incomplete_input')
                        break
                except OperatorTakeover:
                    # The next iteration drains old work before rearming.
                    io.release_all()
                    continue
                except Exception as battle_error:
                    # feedback.md 33: inside a live battle only operator stop, a revoked scope or a closed runtime
                    # ends the run. Any other failure discards the current decision and the loop continues.
                    fatal=getattr(runtime,'_fatal_error',None)
                    if runtime is None or fatal is None or raw_io.cancel.is_set() or fatal(io,battle_error):raise
                    try:runtime.recover_from_error(io,battle_error)
                    except Exception as recover_error:emit({'kind':'battle_loop_recovery_failed','error':str(recover_error)[:300]})
                    for event in runtime.drain_events():emit(event)
                    time.sleep(.02);continue
                time.sleep(.004)
        except Exception as error:
            failure = str(error)
            completion = 'stopped_on_guard_or_failure'
            import traceback
            emit({'kind': 'director_training_failure', 'error': failure,'traceback':traceback.format_exc()})
        finally:
            if operator_control is not None:
                try:operator_control.close()
                except Exception:pass
            if gate is not None:
                for event in gate.input_events[input_event_cursor:]:
                    emit({'kind': 'scoped_input', 'receipt': event})
            if runtime is not None:
                try:
                    runtime.halt_inputs(io)
                    for event in runtime.drain_events():
                        emit(event)
                except Exception as error:
                    failure = (failure+'; ' if failure else '')+'runtime shutdown: '+str(error)
            if terminal_report is None and runtime is not None and not raw_io.cancel.is_set():
                candidate,terminal_frame=observe_training_terminal(capture,context,plan,runtime.world)
                if candidate and candidate['recognized']:
                    terminal_report=candidate;last_frame=terminal_frame
                    completion='battle_inactive_outcome_unverified'
                    record_terminal(candidate,terminal_frame)
            if terminal_report is not None:
                secondary_shutdown_report={'state':'not_applicable_battle_inactive','disabled_observed':False,'failure':None}
                recovery_report={'state':'not_applicable_battle_inactive','stopped_observed':False,'failure':None}
            elif formal and completion=='own_ship_destroyed':
                secondary_shutdown_report={'state':'not_applicable_own_ship_destroyed','disabled_observed':False,'failure':None}
                recovery_report={'state':'not_applicable_own_ship_destroyed','stopped_observed':False,'failure':None}
            elif (formal or args.full_battle) and active_start is not None:
                training_exit_required=not formal;unfinished_battle_takeover_required=formal
                secondary_shutdown_report={'state':'not_attempted_training_exit_required','disabled_observed':False,'failure':None}
                recovery_report={'state':'not_attempted_training_exit_required','stopped_observed':False,'failure':None}
                emit({'kind':'full_battle_training_exit_required','reason':completion,
                    'no_stationary_cleanup_under_enemy_fire':True,'operator_stop_has_priority':raw_io.cancel.is_set()})
            if args.secondary and active_start is not None and context is not None and terminal_report is None and not training_exit_required and not formal:
                secondary_shutdown_report,secondary_frame=shutdown_secondary(raw_io,capture,context,plan,emit,frames,seen)
                emit({'kind':'secondary_shutdown_finished',**secondary_shutdown_report})
                if secondary_frame is not None:last_frame=secondary_frame
                if not secondary_shutdown_report['disabled_observed']:
                    failure=(failure+'; ' if failure else '')+'secondary disable not confirmed: '+str(secondary_shutdown_report.get('failure'))
            if args.navigation and active_start is not None and context is not None and terminal_report is None and not training_exit_required and not formal and raw_io.cancel.is_set():
                recovery_report={'state':'failed','stopped_observed':False,
                    'failure':'input owner stopped; recovery cannot override operator/focus/transport stop'}
                emit({'kind':'stop_recovery_finished',**recovery_report})
            elif args.navigation and active_start is not None and context is not None and terminal_report is None and not training_exit_required and not formal:
                def observe_outcome(world,frame,now_game):
                    if actor is not None:
                        actor.observe_frame(world,frame,decode_main_ui(frame,weapons.ui_schema),now_game)
                        for event in actor.drain_events():emit(event)
                feedback = getattr(getattr(runtime,'controller',None),'feedback',None)
                handoff = feedback.pending_command() if feedback is not None else None
                recovery_report, recovered_frame = recover_stop(raw_io,capture,context,plan,emit,frames,seen,
                    observe_outcome=observe_outcome, **({'pending_command':handoff} if handoff else {}))
                if recovered_frame is not None:last_frame=recovered_frame
                emit({'kind':'stop_recovery_finished',**recovery_report})
                if not recovery_report['stopped_observed']:
                    failure = (failure+'; ' if failure else '')+'stop recovery: '+str(recovery_report.get('failure'))
            if runtime is not None:
                try:runtime.close(io)
                except Exception as error:
                    failure = (failure+'; ' if failure else '')+'planner shutdown: '+str(error)
            try:
                raw_io.stop()
                raw_io.release_all()
            except Exception as error:
                failure = (failure+'; ' if failure else '')+'input release: '+str(error)
            if provider is not None:
                try:
                    provider.close()
                except Exception as error:
                    failure = (failure+'; ' if failure else '')+'director shutdown: '+str(error)
            installed = read(SOURCE/'fields.json')
            if (installed and (installed.get('capture_limits') or {}).get('id') == capture and terminal_report is None
                    and not (SOURCE/'pause.json').exists()):
                (SOURCE/'pause.json').write_text(json.dumps({'state': 'paused',
                    'reason': 'director_asymmetric_finished' if formal else 'director_training_finished', 'capture_id': capture}), encoding='utf-8')
                pause_written = True
            if scope is not None:
                scope.revoke('bounded director training finished')
            evidence=getattr(runtime,'viewport_evidence',None)
            if evidence is not None and evidence.pending:
                try:
                    reviews=list(evidence.drain())
                    for review in reviews:emit(review)
                    if reviews and display_state:
                        collect_fire_review(getattr(runtime,'world',None),final=True)
                        sight_deltas.write(sandbox_log,dict(display_state,operations=reviews))
                except Exception as error:
                    emit(dict(kind='viewport_review_failed',reason=str(error)[:160]))
            emit({'kind': 'director_training_finished', 'completion': completion, 'failure': failure,
                'scope_budget': scope.budget if scope else None, 'scope_input_reservations': gate.receipts if gate else [],
                'probe_pause_requested': pause_written})
    stopped = bool(recovery_report['stopped_observed']) if args.navigation and recovery_report else bool(runtime and runtime.world and runtime.world.telegraph == 0 and
        runtime.world.rudder_command == 0 and runtime.world.speed_knots is not None and abs(runtime.world.speed_knots) < .05)
    report = {'capture_id': capture, 'context': context, 'completion': completion, 'failure': failure,
        'motion_model_identity':motion_bundle['identity'] if motion_bundle is not None else None,
        'initial_hud_capture_elapsed_seconds':initial_hud_capture_elapsed_seconds,
        'last_hud_wait_reasons':list(last_hud_wait[1]) if last_hud_wait else [],
        'frames_archived': len(seen), 'strategic_proposals_archived': len(decision_keys),
        'projection_packets_archived': len(seen_projections),
        'navigation_enabled': args.navigation, 'helm_only':args.helm_only, 'auxiliary_enabled': args.secondary or args.consumables,
        'torpedo_mode_enabled':args.torpedo_cycle_trial,
        'secondary_lock_enabled':args.secondary, 'stopped_observed': stopped,
        'stop_recovery': recovery_report,
        'secondary_shutdown':secondary_shutdown_report,
        'battle_terminal':terminal_report,
        'terminal_fire_feedback':terminal_fire_feedback,
        'training_profile':training_profile_name,'training_exit_required':training_exit_required,
        'unfinished_battle_takeover_required':unfinished_battle_takeover_required,'battle_binding':plan.get('battle_binding'),
        'consumables_enabled':args.consumables,
        'consumable_acknowledgments':getattr(gate,'consumable_acknowledgments',[]) if gate else [],
        'consumable_pending':getattr(gate,'consumable_pending',{}) if gate else {},
        'shots': actor.shots if actor else [], 'fire_scope': fire_scope,
        'reserved_fire_events':main_reservations(actor) if actor else 0,
        'advance_pairs':getattr(getattr(actor,'reload_coverage',None),'reserved',0),
        'complete_advance_pairs':getattr(getattr(actor,'reload_coverage',None),'completed',0),
        'partial_advance_pairs':getattr(getattr(actor,'reload_coverage',None),'partial',0),
        'complete_fire_input_events': sum(bool(s.get('input_sequence_complete')) for s in actor.shots) if actor else 0,
        'partial_fire_input_events': sum(bool(s.get('input_partial')) for s in actor.shots) if actor else 0,
        'reserved_fire_events_without_confirmed_input': sum(not s.get('input_inserted') for s in actor.shots) if actor else 0,
        'observed_all_expected_mount_reload_events': sum(bool(s.get('all_expected_aimed_guns_entered_reload')) for s in actor.shots) if actor else 0,
        'minimum_ready_guns': plan['minimum_ready_guns'],
        'minimum_ready_guns_semantics':'nominal full-battery preference; each shot records its frozen policy and required gun count',
        'main_battery_policy':plan.get('main_battery_policy','legacy_full_battery'),
        'scope_budget': scope.budget if scope else None, 'scope_input_reservations': gate.receipts if gate else [],
        'accepted_decisions': runtime.accepted_decisions if runtime else 0,
        'recovered_errors':getattr(runtime,'recovered_errors',0),
        'expired_decisions': runtime.discarded_decisions if runtime else 0,
        'viewport_discarded_jobs':getattr(runtime,'viewport_discarded_jobs',0),
        'projection_replies': runtime.projections if runtime else 0,
        'main_mouse_packets': actor.packets if actor else 0,
        'camera_mouse_packets_all_owners': sum(e['kind']=='camera_mouse' for e in gate.input_events) if gate else 0,
        'camera_key_pulses': sum(e['kind']=='camera_key' for e in gate.input_events) if gate else 0,
        'input_handoff':getattr(runtime,'input_handoff',None),
        'departure_feedback':departure_feedback(runtime),
        'operator_control':operator_control.receipt() if operator_control is not None else None,
        'checks': actor.checks if actor else [], 'source_hashes': hashes,
        'source_hashes_unchanged': source_hashes() == hashes, 'probe_pause_requested': pause_written,
        'archived_inputs_unchanged':{name:(ROOT/name).is_file() and sha(ROOT/name)==item['sha256']
            for name,item in archive_sources.items()},
        'installed_probe_archive':installed_probe_archive,
        'last_sequence': last_frame['sequence'] if last_frame else None,
        'limitations': ['Support inputs are limited to staged per-action budgets; ammunition switching remains excluded.',
            'Static map evidence does not establish live route safety.',
            'Unverified mount interpretation and model assumptions remain explicit.',
            'Recorded HP changes do not by themselves establish projectile hit attribution.']}
    if plan.get('record_battle_journal') is True:
        journal_status=SOURCE/('journal-'+capture+'-status.json');wait_until=time.monotonic()+2.
        while time.monotonic()<wait_until:
            current=read(journal_status) or {}
            if current.get('state') in ('closed','failed'):break
            time.sleep(.05)
        try:report['probe_journal']=collect_probe_journal(SOURCE,folder,capture,context)
        except (OSError,ValueError) as error:report['probe_journal']={'state':'archive_unverified','reason':str(error)}
    paths['summary'].write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    finalize_with_outcome(folder,paths['summary'])
    print(json.dumps(report, ensure_ascii=False), flush=True)
    # Avoid compression during a manual takeover of an unfinished battle.
    # The runtime, writers and workers are already closed at this point.
    if terminal_report and terminal_report.get('recognized'):
        try:
            storage = compress_finished_battle(folder, SOURCE)
            print(json.dumps({'archive_storage': {k: storage[k] for k in
                ('verified_files', 'saved_bytes', 'errors')}}), flush=True)
        except Exception as error:
            print(json.dumps({'archive_storage_error': str(error)}), flush=True)
    else:
        print(json.dumps({'archive_storage': 'deferred_until_battle_inactive'}), flush=True)
    return report


if __name__ == '__main__':
    main()
