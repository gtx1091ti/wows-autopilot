"""Passive latest-frame navigation preview and validator timing on real records.

No native IO is imported or constructed. Recorded controls are never changed to
acknowledge hypothetical input; no new battle trajectory is represented as fact.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import statistics
import sys
import time
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from wows_autopilot.combat_loop import CombatLoop
from wows_autopilot.control_rollout import MotionParameters
from wows_autopilot.director_training_bridge import DirectorTrainingBridge
from wows_autopilot.main_factory import load_main_pipeline
from wows_autopilot.navigation_validation import validate_navigation
from wows_autopilot.training_execution import TrainingExecutionGate
from wows_autopilot.training_scope import BoundedTrainingScope
from wows_autopilot.world_state import component_rows

SOURCE = ROOT/'evidence/telemetry/trials/director-training-20261205T103222Z/director-frames.jsonl'
SOURCE_NAMES = ('wows_autopilot/combat_loop.py', 'wows_autopilot/control_feedback.py',
    'wows_autopilot/training_execution.py', 'wows_autopilot/training_scope.py',
    'wows_autopilot/navigation_validation.py', 'wows_autopilot/control_rollout.py',
    'wows_autopilot/director_training_bridge.py', 'tools/director_training_worker.cjs',
    'wows_autopilot/battle_director.js', 'wows_autopilot/sustained_tactics.js',
    'tools/replay_director_navigation_execution.py')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def latency(values):
    ordered = sorted(values)
    return {'samples': len(ordered), 'median_ms': statistics.median(ordered) if ordered else None,
        'p95_ms': ordered[min(len(ordered)-1, int(len(ordered)*.95))] if ordered else None,
        'max_ms': max(ordered) if ordered else None,
        'exceeded_150ms_path_permit_window': sum(v > 150 for v in ordered)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--frames', type=int)
    args = parser.parse_args()
    if args.frames is not None and not 1 <= args.frames <= 600:
        raise ValueError('bounded optional frame count required')
    original = SOURCE.read_bytes()
    frames = [json.loads(line) for line in original.splitlines() if line]
    available = len(frames)
    if args.frames is not None:
        frames = frames[:args.frames]
    first = frames[0]
    map_data = json.loads((SOURCE.parent/'director-ocean-public-map.json').read_text(encoding='utf-8'))
    profile = json.loads((ROOT/'output/live-motion-profile.json').read_text())
    params = MotionParameters(**profile['parameters'])
    before_hashes = {name: sha(ROOT/name) for name in SOURCE_NAMES}
    clock = NS(now=50.)
    scope = BoundedTrainingScope(capture_id=first['probe_sampling']['capture_limits']['id'], session=first['session'],
        battle_serial=first['battle_serial'], build='13699633', own_parameter_id=4074714928,
        own_entity_id=first['own_ship']['uiId'], map_name=map_data['mapName'], start_monotonic=clock.now,
        duration_seconds=180, allowed_actions=('camera', 'navigation'), max_navigation_inputs=90)
    gate = TrainingExecutionGate(scope, clock=lambda: clock.now)
    provider = DirectorTrainingBridge(ROOT, map_data, interval=1.)
    weapons, actor, _ = load_main_pipeline(ROOT, max_shots=0, clock=lambda: clock.now)
    validation_times = []
    prepare_times = []
    rows = []
    failures = []
    def check(world, frame, motion, control, torpedoes, now):
        start = time.perf_counter_ns()
        result = validate_navigation(world, frame, motion, control, params, map_data, torpedoes, now)
        validation_times.append((time.perf_counter_ns()-start)/1e6)
        return result
    arena = {'build': '13699633', 'map': map_data['mapName'], 'scenario': 'ST_Test',
        'width_km': map_data['widthKm'], 'height_km': map_data['heightKm']}
    controller = CombatLoop(profile, arena, ROOT/'assets/parameters/13699633', NS(width=3840, height=2160),
        lambda x, n: not .5 < x < 35.5 or not .5 < n < 35.5, weapon_coordinator=weapons,
        main_executor=actor, decision_provider=provider, training_gate=gate, navigation_validator=check)
    try:
        for frame in frames:
            clock.now = 50.+frame['game_clock']-first['game_clock']
            stamp = datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
            start = time.perf_counter_ns()
            decision = controller.prepare(frame, clock.now, stamp, planning_only=True)
            prepare_times.append((time.perf_counter_ns()-start)/1e6)
            world = decision['world']
            gate.observe(world, frame, world.game_clock, clock.now)
            gate.accept(decision)
            preview = controller.preview_execution(decision, clock.now, current_world=world,
                current_frame=frame, allow_navigation=True, allow_auxiliary=False)
            validation = preview['navigation_validation']
            proposal = decision['foundation']['proposal']
            rows.append({'sequence': world.sequence, 'game_clock': world.game_clock,
                'strategic_source_sequence': proposal['sourceSequence'], 'strategic_issued_at': proposal['issuedAt'],
                'strategic_expires_at': proposal['expiresAt'], 'strategic_goal': proposal['strategy']['goal'],
                'firing_side': proposal['tactical']['side'], 'main_target': decision['focus_id'],
                'proposal_target': proposal['execution']['fireTarget'],
                'actual_recorded_controls': {'telegraph': world.telegraph, 'rudder': world.rudder_command},
                'requested_controls': decision['navigation']['control'], 'preview_action': preview['action'],
                'validation_allowed': validation['allowed'], 'validation_hazards': validation['hazards'],
                'validation_milliseconds': validation_times[-1],
                'trajectory_metrics': [{'mode': path['mode'], **path['metrics']} for path in validation['trajectories']],
                'input_submitted': False})
            assert controller.feedback.pending is None and controller.executed_frame is None
            assert scope.budget['reserved'] == {'navigation_inputs': 0, 'fire_events': 0, 'physical_clicks': 0}
            assert proposal['execution']['fireTarget'] == (str(decision['focus_id']) if decision['focus_id'] is not None else None)
    except Exception as error:
        failures.append({'sequence': frame.get('sequence'), 'error': str(error), 'type': type(error).__name__})
    finally:
        provider.close()
    result = {'kind': 'immutable_recorded_navigation_previews_no_counterfactual_ack',
        'source': str(SOURCE.relative_to(ROOT)), 'source_sha256': hashlib.sha256(original).hexdigest(),
        'source_unchanged': SOURCE.read_bytes() == original, 'available_frames': available,
        'selected_frames': len(frames), 'processed_frames': len(rows), 'failures': failures,
        'validation_latency': latency(validation_times), 'strategic_prepare_latency_separate': latency(prepare_times),
        'allowed_frames': sum(row['validation_allowed'] for row in rows),
        'hazards': dict(Counter(h['kind'] for row in rows for h in row['validation_hazards'])),
        'proposed_keys': dict(Counter((row['preview_action'] or {}).get('key') for row in rows)),
        'scope_budget': scope.budget, 'native_input_backend_constructed': False, 'native_inputs': 0,
        'source_hashes': before_hashes,
        'source_hashes_unchanged': before_hashes == {name: sha(ROOT/name) for name in SOURCE_NAMES},
        'rows': rows,
        'limits': ['Recorded camera, position and controls do not respond to these previews.',
            'No hypothetical navigation action is reported as acknowledged or effective.',
            'Timing is host measurement on this record and does not guarantee real-time deadlines.',
            'The 16-second trajectories are model predictions, not observed future movement.']}
    destination = ROOT/'output/director-navigation-execution-replay.json'
    destination.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({key: value for key, value in result.items() if key not in ('rows', 'source_hashes')}, ensure_ascii=False))
    return result


if __name__ == '__main__':
    main()
