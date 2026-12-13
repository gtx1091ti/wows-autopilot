"""Stage a bounded whole-battle execution test; deploy only explicitly."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.run_director_training import SOURCE, source_hashes, validate_plan, next_battle_fields
from wows_autopilot.training_profile import SHORT,FULL,training_profile_limits,consumable_profile_limits


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--deploy', action='store_true')
    parser.add_argument('--shots', type=int, default=0)
    parser.add_argument('--fire-mode', choices=('single', 'salvo'), default='single')
    parser.add_argument('--navigation', action='store_true')
    parser.add_argument('--capture-feedback', action='store_true', help='Collect bounded feedback for shot correlation')
    parser.add_argument('--secondary', action='store_true')
    parser.add_argument('--consumables', action='store_true')
    parser.add_argument('--full-battle', action='store_true')
    parser.add_argument('--seconds', type=int, default=45)
    args = parser.parse_args()
    profile=FULL if args.full_battle else SHORT;caps=training_profile_limits(profile)
    if (not 20 <= args.seconds <= (caps['max_duration_seconds'] if args.full_battle else (120 if args.navigation else 60)) or
        not 0<=args.shots<=(caps['max_fire_events'] if args.full_battle else (3 if args.navigation else 2)) or
        args.full_battle and not args.navigation):
        raise ValueError('bounded trial duration and shots required')
    old_path = ROOT/'output/fire-control-live-trial-plan.json'
    old = json.loads(old_path.read_text(encoding='utf-8'))
    if old.get('live_tests_paused_by_user') or old.get('user_resume_authorization') != '允许自动恢复所有测试':
        raise ValueError('restored automatic-test authorization required')
    digest = hashlib.sha256((ROOT/'sandbox/TelemetryProbe/Main.py').read_bytes()).hexdigest()
    verified = json.loads((ROOT/'output/probe-capture-limit-validation.json').read_text())
    if not verified['passed'] or verified['source_sha256'] != digest or hashlib.sha256((SOURCE/'Main.py').read_bytes()).hexdigest() != digest:
        raise ValueError('current installed source and capture guard must match')
    paused = json.loads((SOURCE/'paused-status.json').read_text())
    stopped=(paused.get('state')=='paused' and (paused.get('sampling_active') is False or
        'sampling_active' not in paused and paused.get('sampling_callback_registered') is False))
    if not stopped or not (SOURCE/'pause.json').exists():
        raise ValueError('previous capture must be stopped before staging next test')
    if args.capture_feedback and paused.get('loaded_source_sha256') != digest:
        raise ValueError('paused receipt does not identify installed feedback probe')
    capture = 'director-training-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    limits = dict(id=capture, purpose=FULL if args.full_battle else ('moving_aim_lab' if args.navigation else 'static_aim_lab'),
                  wall_seconds=caps['max_capture_wall_seconds'] if args.full_battle else (300 if args.navigation else 180),
                  samples=caps['max_capture_samples'] if args.full_battle else (600 if args.navigation else 360),
                  start_when='battle_active')
    fields = json.loads((ROOT/'sandbox/TelemetryProbe/fields.json').read_text(encoding='utf-8'))
    fields.update(next_battle_fields(paused,capture))
    fields['wait_for_battle_shown']=True
    fields.update(revision=capture, include_diagnostics=False, include_port_progress=False,
                  inspect_ship_motion=False, enable_projection_queries=True, enable_fast_projection=True,
                  include_projection_map_positions=True,
                  trace_limit=0, record_battle_journal=True, capture_limits=limits)
    if args.capture_feedback:
        fields['capture_feedback_events'] = True
    path = ROOT/'output/director-training-fields.json'
    path.write_text(json.dumps(fields, indent=2), encoding='utf-8')
    plan = dict(capture_id=capture, build='13699633', experiment='director_training',
        training_profile=profile,full_battle_training_authorized=args.full_battle,
        user_resume_authorization=old['user_resume_authorization'], live_tests_paused_by_user=False,
        authorization='Authorized automatic tests; director camera/main/navigation trial with explicit input budgets and observed stop recovery.',
        source_sha256=digest, staged_fields=str(path), staged_fields_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        runtime_source_hashes=source_hashes(), capture_limits=limits, director_training_authorized=True,
        camera_inputs_authorized=True, projection_camera_validation_authorized=True,
        fast_projection_enabled=True, manual_restart_pending=False, auto_pause_implemented=True,automatic_hud_start=True,
        navigation_allowed=args.navigation, auxiliary_inputs_authorized=False,
        consumables_authorized=args.consumables,
        consumable_limits={name:limit if args.consumables else 0 for name,limit in consumable_profile_limits(profile).items()},
        secondary_lock_authorized=args.secondary, max_secondary_locks=6 if args.secondary else 0,
        secondary_shutdown_authorized=args.secondary,secondary_shutdown_seconds=10 if args.secondary else 0,
        max_navigation_inputs=args.seconds if args.navigation else 0,
        stop_recovery_authorized=args.navigation, recovery_seconds=120 if args.navigation else 0,
        max_recovery_inputs=12 if args.navigation else 0,
        firing_allowed=bool(args.shots), max_main_fire_events=args.shots,
        max_main_fire_clicks=args.shots*(2 if args.fire_mode=='salvo' else 1), authorized_fire_modes=[args.fire_mode],
        structured_fire_validation_authorized=bool(args.shots), secondary_disabled_confirmed=not args.secondary,
        minimum_ready_guns=4 if args.shots and args.fire_mode=='salvo' else 1,
        main_battery_policy='prefer_full_allow_opportunistic',
        record_battle_journal=True,
        projection_map_calibration_enabled=True,
        training_seconds=args.seconds, combined_runtime_validation_authorized=False, deployed=args.deploy,
        status='staged_director_navigation_training' if args.navigation else 'staged_director_camera_training')
    folder = ROOT/'evidence/telemetry/trials'/capture
    folder.mkdir(parents=True, exist_ok=False)
    if args.capture_feedback:
        shutil.copy2(SOURCE/'paused-status.json', folder/'initial-pause-receipt.json')
    shutil.copy2(old_path, folder/'previous-live-plan.json')
    shutil.copy2(SOURCE/'fields.json', folder/'previous-fields.json')
    shutil.copy2(SOURCE/'pause.json', folder/'previous-pause.json')
    if args.deploy:
        shutil.copy2(path, SOURCE/'fields.json')
        validate_plan(plan, argparse.Namespace(seconds=args.seconds, shots=args.shots, fire_mode=args.fire_mode,
            navigation=args.navigation,secondary=args.secondary,consumables=args.consumables,full_battle=args.full_battle))
        old_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding='utf-8')
        (SOURCE/'pause.json').unlink()
    else:
        (ROOT/'output/director-training-staged-plan.json').write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(dict(capture_id=capture, deployed=args.deploy, limits=limits, training_seconds=args.seconds,
                          probe_activation='next_battle_event' if paused.get('event_rearm_protocol')==1 else 'load_updated_probe_once',
                          firing_events=args.shots, fire_mode=args.fire_mode, navigation=args.navigation,profile=profile,
                          consumable_limits=plan['consumable_limits'])))


if __name__ == '__main__':
    main()
