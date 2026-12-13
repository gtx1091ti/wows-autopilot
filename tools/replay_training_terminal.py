"""Replay terminal guards on fixed recorded frames; never send game input."""
import argparse
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.training_terminal import BattleEndTransitionGuard, classify_bound_battle_end
from wows_autopilot.world_state import WorldBuilder, component_rows


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def utc(value):
    value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replay(directory):
    directory = Path(directory).resolve()
    frames_path, events_path = directory/'director-frames.jsonl', directory/'director-training.jsonl'
    frames = [json.loads(line) for line in frames_path.read_text(encoding='utf-8').splitlines() if line.strip()]
    events = [json.loads(line) for line in events_path.read_text(encoding='utf-8').splitlines() if line.strip()]
    if not frames or any(b['sequence'] <= a['sequence'] for a, b in zip(frames, frames[1:])):
        raise ValueError('ordered original full frames required')
    capture = directory.name
    context = (frames[0]['session'], frames[0]['battle_serial'])
    guard, builder = BattleEndTransitionGuard(capture, context), WorldBuilder()
    decisions, frame_by_sequence = {}, {}
    for frame in frames:
        world = builder.build(frame, utc(frame['utc']))
        # Capture elapsed wall time is the probe's recorded monotonic offset.
        # It is not replaced with a fabricated host receive timestamp.
        result = guard.observe(world, frame, now_game=frame['game_clock'],
                               now_monotonic=frame['probe_sampling']['capture_elapsed_wall_seconds'])
        decisions[frame['sequence']] = result
        frame_by_sequence[frame['sequence']] = frame
    navigation = [event['receipt'] for event in events if event.get('kind') == 'scoped_input' and
                  event.get('receipt', {}).get('kind') == 'navigation_key']
    masked, unknown = [], []
    for receipt in navigation:
        sequence = receipt['observed_sequence']
        decision = decisions.get(sequence)
        if decision is None:
            unknown.append({'receipt': receipt, 'reason': 'original_observed_full_frame_not_archived'})
            continue
        if decision['hold_inputs']:
            # Account for the native action arriving after its source frame.
            # Receipt game time is recorded; the intra-frame wall offset below
            # is an explicit approximation, not an additional observed clock.
            frame = frame_by_sequence[sequence]
            age = receipt['now_game']-frame['game_clock']
            wall_estimate = frame['probe_sampling']['capture_elapsed_wall_seconds']+age
            hold = decision['hold']
            if age >= 0 and receipt['now_game'] < hold['until_game'] and wall_estimate < hold['until_monotonic']:
                masked.append({'original_receipt': receipt, 'guard': decision,
                    'seconds_after_death_game': receipt['now_game']-hold['started_game'],
                    'receipt_frame_age_game_seconds': age,
                    'estimated_remaining_wall_hold_seconds': hold['until_monotonic']-wall_estimate,
                    'counterfactual': 'Would skip this original navigation input while waiting for an explicit terminal receipt.'})
    paused, pause = read(directory/'final-paused-status.json'), read(directory/'final-pause.json')
    final_frame = read(directory/'final-snapshot.json')
    plan = read(directory/'director-plan.json')
    # configure_capture writes a canonical limits object: it omits the default
    # battle_active start flag and field_capture purpose. Keep numeric budgets
    # unchanged and report this representation difference explicitly.
    declared_limits = deepcopy(plan['capture_limits'])
    effective_limits = deepcopy(declared_limits)
    if effective_limits.get('start_when', 'battle_active') == 'battle_active':
        effective_limits.pop('start_when', None)
        effective_limits.pop('wait_wall_seconds', None)
    else:
        effective_limits.setdefault('wait_wall_seconds', 300)
    if effective_limits.get('purpose', 'field_capture') == 'field_capture':
        effective_limits.pop('purpose', None)
    # This evaluates classification at the historical detection time, not now.
    as_of = utc(paused['utc'])+timedelta(seconds=.1)
    final_world = WorldBuilder().build(final_frame, as_of)
    initial = frames[0]
    kwargs = dict(capture_id=capture, context=context, limits=effective_limits,
        build=str(initial['game_version']).split(',')[-1].strip(), own_entity_id=initial['own_ship']['uiId'],
        own_parameter_id=initial['own_ship']['parameter_binding']['parameter_id'],
        map_name=component_rows(initial, 'battleInfo')[0]['mapName'], now_utc=as_of)
    actual = classify_bound_battle_end(paused, pause, final_frame, final_world, **kwargs)
    synthetic = classify_bound_battle_end(paused, deepcopy(paused), final_frame, final_world, **kwargs)
    witness_path = directory/'ui-terminal-witness.json'
    witness = ({'path': str(witness_path.relative_to(ROOT)) if witness_path.is_relative_to(ROOT) else str(witness_path),
                'sha256': digest(witness_path), 'record': read(witness_path), 'used_by_classifier': False}
               if witness_path.exists() else {'available': False, 'used_by_classifier': False})
    return {'capture_id': capture, 'native_inputs': 0,
        'source_files_sha256': {p.name: digest(p) for p in (frames_path, events_path,
            directory/'final-paused-status.json', directory/'final-pause.json', directory/'final-snapshot.json')},
        'classifier_source_sha256': digest(ROOT/'wows_autopilot/training_terminal.py'),
        'frames_replayed': len(frames), 'first_sequence': frames[0]['sequence'], 'last_sequence': frames[-1]['sequence'],
        'guard_monotonic_time_basis': 'Recorded probe capture_elapsed_wall_seconds at each full frame.',
        'held_frames': [{'sequence': seq, 'game_clock': frame_by_sequence[seq]['game_clock'],
                        'capture_elapsed_wall_seconds': frame_by_sequence[seq]['probe_sampling']['capture_elapsed_wall_seconds'],
                        **decision} for seq, decision in decisions.items() if decision['hold_inputs']],
        'original_navigation_inputs': len(navigation), 'original_navigation_inputs_that_would_be_held': masked,
        'navigation_inputs_not_assessed': unknown,
        'terminal_classification_as_of_utc': as_of.isoformat(),
        'capture_limit_representation': {'declared_plan': declared_limits, 'producer_normalized': effective_limits,
            'numeric_budgets_changed': False, 'reason': 'Match the documented configure_capture output representation; do not relax deadline/sample limits.'},
        'actual_archived_terminal_pair': actual,
        'synthetic_producer_pair_experiment': {'synthetic_reconstruction': True, 'not_archived_original_pause': True,
            'basis': 'Probe stop_sampling writes the same state to pause.json and paused-status.json. The original pause was later overwritten by the host; copying the retained status here is an explicitly synthetic test input.',
            'classification': synthetic},
        'independent_ui_witness': witness,
        'limitations': ['Recorded physical frames are held fixed. Suppressing W here does not simulate a new trajectory, damage outcome or victory.',
            'The guard checks newly observed death, not absence of hidden enemies. It pauses at most 1.5 seconds, then resumes ordinary search if the battle remains active.',
            'Original receipt observed_sequence binds each input to its archived frame. Within-frame wall delay uses the recorded game-clock age as an approximation.',
            'The real archived pause/status pair remains not_confirmed when the host overwrote the original pause.',
            'UI victory evidence is separate and never substitutes for the terminal classifier inputs.'],
        'weapon_release_authorized': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', nargs='?', type=Path,
                        default=ROOT/'evidence/telemetry/trials/director-training-20261205T122843Z')
    parser.add_argument('--output', type=Path, default=ROOT/'output/training-terminal-replay.json')
    args = parser.parse_args()
    report = replay(args.capture)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'frames': report['frames_replayed'], 'held_frames': [f['sequence'] for f in report['held_frames']],
        'held_navigation': [{'key': r['original_receipt']['key'], 'source_sequence': r['original_receipt']['source_sequence'],
                            'observed_sequence': r['original_receipt']['observed_sequence']}
                           for r in report['original_navigation_inputs_that_would_be_held']],
        'actual_terminal_pair': report['actual_archived_terminal_pair']['state'],
        'synthetic_pair': report['synthetic_producer_pair_experiment']['classification']['state'], 'native_inputs': 0}))


if __name__ == '__main__':
    main()
