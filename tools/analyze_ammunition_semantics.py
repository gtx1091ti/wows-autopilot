"""Read-only evidence analysis of bounded live ammunition experiments.

This does not run input, arm the probe, change a keymap, or grant firing
permission. A selected shell ID is deliberately not treated as loaded ammo.
"""
import argparse
from collections import defaultdict
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.weapon_ui import decode_main_ui
from wows_autopilot.world_state import component_rows


def _stamp(frame):
    return {'sequence': frame['sequence'], 'game_clock': frame['game_clock']}


def _ammo(frame):
    fire = (frame.get('own_ship') or {}).get('fire_control') or {}
    selected = fire.get('selected_ammo_ids', {}).get('main')
    params = fire.get('ammo_parameters', {}).get('main') or {}
    if type(selected) is not int or params.get('id') != selected or params.get('ammoType') not in ('AP', 'HE'):
        return None
    return {'id': selected, 'type': params['ammoType']}


def _input_groups(inputs):
    groups = []
    for pulse in inputs:
        if not pulse.get('input_inserted'):
            continue
        instant = datetime.fromisoformat(pulse['at_utc'])
        previous = groups[-1] if groups else None
        if (previous and previous['key'] == pulse['key'] and
                0 <= (instant - previous['_last']).total_seconds() <= .4):
            previous['presses'] += 1
            previous['last_source_frame'] = pulse['sequence']
            previous['_last'] = instant
        else:
            groups.append({'key': pulse['key'], 'presses': 1,
                           'first_source_frame': pulse['sequence'],
                           'last_source_frame': pulse['sequence'], '_last': instant})
    return [{k: v for k, v in group.items() if k != '_last'} for group in groups]


def analyze_frames(frames, inputs, schema):
    """Analyze one ordered battle capture; evidence cannot cross contexts."""
    if not frames:
        return {'frames_analyzed': 0, 'changes': [], 'input_groups': _input_groups(inputs),
                'round_trip_ui_reload_complete': False, 'weapon_release_authorized': False}
    context = (frames[0].get('session'), frames[0].get('battle_serial'))
    previous = None
    last_ammo = None
    last_states = {}
    active_change = None
    changes = []
    ui_values = defaultdict(set)
    invalid_ui = []
    ammo_identities = {}
    state_changes = []
    groups = _input_groups(inputs)
    for frame in frames:
        if (frame.get('session'), frame.get('battle_serial')) != context:
            raise ValueError('capture contains multiple battle contexts')
        if previous and (frame['sequence'] <= previous['sequence'] or frame['game_clock'] < previous['game_clock']):
            raise ValueError('capture frames must be strictly ordered')
        stamp = _stamp(frame)
        ammo = _ammo(frame)
        if ammo:
            if ammo['id'] in ammo_identities and ammo_identities[ammo['id']] != ammo['type']:
                raise ValueError('shell identity changed ammo type')
            ammo_identities[ammo['id']] = ammo['type']
        ui = decode_main_ui(frame, schema)
        states = {g['ui_gun_id']: g['state_name'] for g in ui['guns']} if ui['state'] == 'decoded_ui_observation' else {}
        if not states:
            invalid_ui.append(stamp)
        if states != last_states:
            state_changes.append({**stamp, 'ammo': ammo, 'states': states})
        vehicle = component_rows(frame, 'selfVehicle')
        if len(vehicle) == 1:
            for field in ('selectedWeapon', 'selectedAmmo', 'selectedNextAmmo'):
                ui_values[field].add(json.dumps(vehicle[0].get(field)))
        reload_values = [w.get('canForceReload') for w in component_rows(frame, 'weapon') if w.get('type') == 0]
        ui_values['canForceReload'].add(json.dumps(reload_values))

        if ammo and last_ammo and ammo != last_ammo:
            if active_change:
                active_change['incomplete_reason'] = 'another_ammunition_change_before_readiness'
            preceding = [g for g in groups if g['last_source_frame'] < frame['sequence']]
            nearest = preceding[-1] if preceding else None
            active_change = {**stamp, 'from_ammo': last_ammo, 'to_ammo': ammo,
                'preceding_input_group': nearest,
                'selection_ack_observed': True, 'selected_id_changed_before_ready': bool(states) and any(s != 'READY' for s in states.values()),
                'required_gun_ids': sorted({g for g, s in states.items() if s != 'DESTROYED'} |
                                           {g for g, s in last_states.items() if s != 'DESTROYED'}),
                'post_change_reload_seen': {}, 'ui_reload_complete': False,
                'ready': None, 'incomplete_reason': 'capture_ended_before_readiness'}
            changes.append(active_change)
        if active_change:
            # Invalid ammo/UI samples cannot establish a reload edge or readiness.
            # Keep the original gun set; disappearing mounts do not become READY.
            if ammo == active_change['to_ammo'] and states:
                for gun, state in states.items():
                    if state == 'SWITCHING_AMMO' or (state == 'RELOAD' and last_states.get(gun) == 'READY'):
                        active_change['post_change_reload_seen'][str(gun)] = stamp
                required = active_change['required_gun_ids']
                if (required and all(states.get(g) == 'READY' and str(g) in active_change['post_change_reload_seen'] for g in required)):
                    active_change.update(ui_reload_complete=True, ready=stamp, incomplete_reason=None,
                        observed_reload_seconds=frame['game_clock'] - active_change['game_clock'])
                    active_change = None
        # Missing fields break adjacency; do not infer READY->RELOAD across them.
        last_ammo = ammo
        last_states = states
        previous = frame
    initial = _ammo(frames[0])
    final = _ammo(frames[-1])
    complete = bool(len(changes) >= 2 and initial and final == initial and all(c['ui_reload_complete'] for c in changes))
    return {'context': list(context), 'frames_analyzed': len(frames),
        'first': _stamp(frames[0]), 'last': _stamp(frames[-1]),
        'ammo_identities': ammo_identities, 'input_groups': groups, 'changes': changes,
        'gun_state_changes': state_changes, 'invalid_ui_frames': invalid_ui,
        'ui_field_values': {k: [json.loads(v) for v in sorted(values)] for k, values in ui_values.items()},
        'round_trip_ui_reload_complete': complete,
        'projectile_ammunition_verified': False, 'weapon_release_authorized': False,
        'interpretation': 'Selection plus a new per-mount reload-to-ready cycle is observed UI evidence, not a projectile/impact or firing authorization.'}


def analyze_capture(directory, schema):
    directory = Path(directory)
    path = directory / 'frames.jsonl'
    frames = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
    archived_count = len(frames)
    final_path = directory / 'final-snapshot.json'
    final_added = False
    if final_path.exists():
        final = json.loads(final_path.read_text(encoding='utf-8'))
        if ((final.get('probe_sampling', {}).get('capture_limits') or {}).get('id') == directory.name and frames and
                (final.get('session'), final.get('battle_serial')) == (frames[0].get('session'), frames[0].get('battle_serial')) and
                final['sequence'] > frames[-1]['sequence']):
            frames.append(final)
            final_added = True
    inputs_path = directory / 'ammo-inputs.json'
    inputs = json.loads(inputs_path.read_text(encoding='utf-8'))
    result = analyze_frames(frames, inputs, schema)
    result.update(capture_id=directory.name, source=str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path),
                  frames_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                  inputs_sha256=hashlib.sha256(inputs_path.read_bytes()).hexdigest(),
                  archived_frames=archived_count, final_snapshot_added=final_added,
                  successful_key_pulses=sum(bool(p.get('input_inserted')) for p in inputs))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('captures', nargs='*', type=Path)
    parser.add_argument('--output', type=Path, default=ROOT / 'output/ammunition-live-evidence.json')
    args = parser.parse_args()
    captures = args.captures or [ROOT / 'evidence/telemetry/trials' / name for name in
        ('ammo-observation-20261205T091502Z', 'ammo-observation-20261205T100106Z')]
    schema = json.loads((ROOT / 'assets/ui/13699633/weapon-ui-schema.json').read_text(encoding='utf-8'))
    analyses = [analyze_capture(p.resolve(), schema) for p in captures]
    round_trip = any(a['round_trip_ui_reload_complete'] for a in analyses)
    report = {'scope': 'Read-only analysis; no runtime/keymap changes', 'captures': analyses,
        'loaded_ui_round_trip_observed': round_trip,
        'limitations': ['No firing: projectile ammo identity is unverified.',
                        'Constant selectedAmmo/selectedNextAmmo/canForceReload cannot confirm queued or loaded ammunition.',
                        'Single-key queued-selection semantics are not established by these captures.'],
        'captures_without_key_inputs': [a['capture_id'] for a in analyses if not a['successful_key_pulses']],
        'minimal_followup': None if round_trip else 'Start from HUD visible and four main mounts READY; double key 1, observe all four new reload-to-ready edges, double key 2, observe all four new reload-to-ready edges. Keep no firing/navigation. Existing full cycles suggest about 55–60 s after initial readiness; a 90 s cap is sufficient only if the HUD gate is ready promptly.',
        'weapon_release_authorized': False}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'output': str(args.output), 'captures': len(analyses),
                      'ui_round_trip': report['loaded_ui_round_trip_observed'],
                      'changes': [len(a['changes']) for a in analyses]}))


if __name__ == '__main__':
    main()
