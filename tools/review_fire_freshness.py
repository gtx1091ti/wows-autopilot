"""Audit recorded prepress ages and isolate main-shot outcomes from earlier damage."""
import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('capture_id')
    parser.add_argument('--run-name', default='freshness-2-fire')
    args = parser.parse_args()
    for value in (args.capture_id, args.run_name):
        if not value or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in value):
            raise ValueError('invalid evidence identity')
    folder = ROOT/'evidence/telemetry/trials'/args.capture_id
    summary = read(folder/(args.run_name+'-summary.json'))
    frames = [json.loads(line) for line in (folder/'frames.jsonl').read_text(encoding='utf-8').splitlines()]
    events = [json.loads(line) for line in (folder/(args.run_name+'.jsonl')).read_text(encoding='utf-8').splitlines()]
    inputs = [e for e in events if e['kind'] == 'shot_input']
    outcomes = [e for e in events if e['kind'] == 'shot_outcome']
    if (summary['failure'] or not summary['all_requested_shots_observed'] or
            len(inputs) != len(outcomes) or len(inputs) != 2):
        raise ValueError('two complete shots required for this review')
    if len({(f['session'], f['battle_serial']) for f in frames}) != 1:
        raise ValueError('mixed battle frames')
    if any(f['probe_sampling']['capture_limits']['id'] != args.capture_id for f in frames):
        raise ValueError('mixed capture frames')
    hp_changes, previous = [], None
    for frame in frames:
        hp = frame['components']['visible_entities'].get(str(summary['target_id']), {}).get('health', {}).get('value')
        if hp is not None and hp != previous:
            hp_changes.append({'game_clock': frame['game_clock'], 'hp': hp})
            previous = hp
    records = []
    for shot, outcome in zip(inputs, outcomes):
        if shot['number'] != outcome['number'] or not shot['input_inserted']:
            raise ValueError('input/outcome mismatch')
        ages = shot['input_freshness']
        if (not ages['locally_current'] or ages['source_update_times_verified'] or
                any(not 0 <= age <= ages['limits_seconds'][key] for key, age in ages['ages_seconds'].items())):
            raise ValueError('freshness result inconsistent')
        before = [h for h in hp_changes if h['game_clock'] <= shot['input_game_clock']]
        if not before or before[-1]['hp'] != shot['hp_before']:
            raise ValueError('shot HP baseline not supported by raw frames')
        after = [f['components']['visible_entities'].get(str(summary['target_id']), {}).get('health', {}).get('value')
                 for f in frames if shot['input_game_clock'] < f['game_clock'] <= shot['input_game_clock']+shot['flight_time_s']+3]
        after = [hp for hp in after if hp is not None]
        if not after or shot['hp_before']-min(after) != outcome['observed_hp_loss']:
            raise ValueError('shot HP outcome not supported by raw frames')
        ribbons = outcome['ribbon_events']
        if any(r['ribbon_id'] == 13 for r in ribbons):
            raise ValueError('concurrent secondary hit observed')
        records.append({'number': shot['number'], 'input_game_clock': shot['input_game_clock'],
                        'aim_part': shot['aim_part'], 'freshness': ages,
                        'decision_to_prepress_seconds': shot['input_game_clock']-shot['decision_game_clock'],
                        'aim_error_ui_pixels': shot['check']['aim_error_ui_pixels'],
                        'hp_stable_before_press_seconds': shot['input_game_clock']-before[-1]['game_clock'],
                        'hp_loss': outcome['observed_hp_loss'], 'ribbon_ids': [r['ribbon_id'] for r in ribbons],
                        'main_hit_observed': any(r['ribbon_id'] in (8, 14, 15, 16, 17) for r in ribbons)})
    manifest = read(folder/'implementation.json')
    matches = {name: hashlib.sha256((ROOT/name).read_bytes()).hexdigest() == digest
               for name, digest in manifest['files'].items()}
    pause = read(folder/'pause-status.json')
    report = {'capture_id': args.capture_id, 'shots': records, 'hp_changes': hp_changes,
              'current_implementation_matches': matches,
              'sampling_stopped': pause['sampling_active'] is False,
              'limitations': ['Client read ages are not server-update ages.',
                             'Two training shots; own Schlieffen stopped, target Yamato moving.',
                             'The prepress check cannot eliminate OS scheduling or input-processing delay after it.',
                             'A selected coarse body reference is not proof of the exact armor plate struck.',
                             'Earlier secondary damage is excluded using raw HP baselines and event timing.']}
    (folder/'fire-freshness-review.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    (ROOT/'output/fire-freshness-live-review.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
