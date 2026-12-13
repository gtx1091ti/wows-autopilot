"""Replay recorded ammo inputs through the real feedback and release gate.

No native backend is constructed. Receipts describe historical input; replay
registers their semantic requests but sends no keys, mouse input, or shots.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.analyze_ammunition_semantics import analyze_capture
from wows_autopilot.ammunition_feedback import AmmunitionFeedback
from wows_autopilot.combat_loop import CombatLoop
from wows_autopilot.main_weapon_executor import MainWeaponExecutor
from wows_autopilot.world_state import WorldBuilder


def read_capture(directory):
    directory = Path(directory)
    frames = [json.loads(line) for line in (directory / 'frames.jsonl').read_text(encoding='utf-8').splitlines() if line.strip()]
    final_path = directory / 'final-snapshot.json'
    if final_path.exists() and frames:
        final = json.loads(final_path.read_text(encoding='utf-8'))
        if (final.get('session'), final.get('battle_serial')) == (frames[0].get('session'), frames[0].get('battle_serial')) and final['sequence'] > frames[-1]['sequence']:
            if ((final.get('probe_sampling') or {}).get('capture_limits') or {}).get('id') != directory.name:
                raise ValueError('final snapshot capture mismatch')
            frames.append(final)
    return frames, json.loads((directory / 'ammo-inputs.json').read_text(encoding='utf-8'))


def declared_keymap(build, ship_id):
    return {'source': 'Explicit test hypothesis, to be checked against completed live capture',
            'build': build, 'ship_parameter_id': ship_id, 'native_verified': False,
            'bindings': {'AP': {'key': '2', 'presses': 2, 'semantics': 'force_reload'},
                         'HE': {'key': '1', 'presses': 2, 'semantics': 'force_reload'}},
            'ammo_ids': {'AP': 4171219760, 'HE': 4172268336}}


def pulse_groups(inputs):
    groups = []
    for pulse in inputs:
        if not pulse.get('input_inserted'):
            continue
        previous = groups[-1][-1] if groups else None
        delta = ((datetime.fromisoformat(pulse['at_utc']) - datetime.fromisoformat(previous['at_utc'])).total_seconds()
                 if previous else None)
        if previous and pulse['key'] == previous['key'] and 0 <= delta <= .4:
            groups[-1].append(pulse)
        else:
            groups.append([pulse])
    return groups


def replay_frames(frames, inputs, schema, keymap):
    feedback = AmmunitionFeedback(keymap, ui_schema=schema)
    actor = MainWeaponExecutor(SimpleNamespace(), max_shots=0, clock=lambda: 0.)
    controller = CombatLoop.__new__(CombatLoop)
    controller.main_executor = actor
    controller.ammunition_feedback = feedback
    builder = WorldBuilder()
    groups = pulse_groups(inputs)
    by_frame = {}
    excluded = []
    for group in groups:
        matching = [ammo for ammo, binding in keymap['bindings'].items()
                    if binding['key'] == group[0]['key'] and binding['presses'] == len(group)]
        if len(matching) != 1:
            excluded.append({'source_frame': group[0]['sequence'], 'key': group[0]['key'], 'presses': len(group),
                             'reason': 'Not the declared forced-reload key sequence; no queued-selection inference.'})
            continue
        if any(p['sequence'] != group[0]['sequence'] for p in group):
            raise ValueError('this receipt replay requires each short key burst to share a source frame')
        by_frame.setdefault(group[0]['sequence'], []).append((matching[0], group))
    events, requests, observations = [], [], []
    for frame in frames:
        captured = datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
        world = builder.build(frame, captured)
        report = controller.observe_ammunition(world, frame, world.game_clock)
        for event in report['events']:
            events.append({'sequence': frame['sequence'], 'game_clock': frame['game_clock'],
                           'ammunition_gate_blocked': bool(actor.release_blockers.get('ammunition')), **event})
        observations.append({'sequence': frame['sequence'], 'stage': 'observation',
                             'ammo': report['observed_ammo'], 'state': report['state'],
                             'ammunition_gate_blocked': bool(actor.release_blockers.get('ammunition'))})
        for desired, group in by_frame.get(frame['sequence'], []):
            own = next(s for s in world.ships if s.own)
            enemies = [s for s in world.ships if not s.own and s.alive and s.team_id != own.team_id]
            if not enemies:
                raise ValueError('recorded forced reload has no currently observed enemy for a valid production target lease')
            pulse_times = []
            for pulse in group:
                delay = (datetime.fromisoformat(pulse['at_utc']) - captured).total_seconds()
                if not 0 <= delay <= feedback.max_age:
                    raise ValueError('recorded input used an observation outside the current freshness contract')
                if pulse.get('game_clock') != frame['game_clock'] or pulse['before']['ammo_id'] != report['observed_ammo_id']:
                    raise ValueError('recorded receipt and source frame disagree')
                pulse_times.append(world.game_clock + delay)
            now = pulse_times[0]
            lease = {'context': world.source_session + '/' + str(world.battle_serial),
                     'source_frame': world.sequence, 'target_id': enemies[0].entity_id,
                     'issued_at': now, 'expires_at': now + 1.5}
            actor.context = (world.source_session, world.battle_serial, lease['target_id'])
            action = feedback.propose(world, frame, now, desired, lease)
            if action is None:
                raise ValueError('historical forced-reload request rejected: ' + feedback.last_reason)
            feedback.submitted(action, world, frame, now)
            for pulse_time in pulse_times:
                feedback.validate_pending_input(action, world, frame, pulse_time)
            after = controller.observe_ammunition(world, frame, pulse_times[-1])
            if not after['main_release_blocked_by_ammunition'] or 'ammunition' not in actor.release_blockers:
                raise AssertionError('recorded ammo request failed to block the real main release gate')
            requests.append({'request_id': action['request_id'], 'source_frame': world.sequence,
                             'desired_ammo': desired, 'observed_ammo': report['observed_ammo'],
                             'key': action['key'], 'presses': action['presses'],
                             'recorded_receipts_validated': len(group), 'native_inputs_in_replay': 0,
                             'ammunition_gate_blocked': True,
                             'target_lease_scope': 'Replay-only lease to a currently observed enemy; no claim about historical strategic target selection.'})
            observations.append({'sequence': frame['sequence'], 'stage': 'recorded_request',
                                 'ammo': after['observed_ammo'], 'state': after['state'],
                                 'ammunition_gate_blocked': True})
    acknowledgments = [e for e in events if e['kind'] == 'ammunition_selection_acknowledged']
    revalidations = [e for e in events if e['kind'] == 'ammunition_reload_ui_revalidated']
    continuously_blocked = True
    for request in requests:
        proofs = [e for e in revalidations if e['source_frame'] > request['source_frame'] and
                  e['ammo_id'] == keymap['ammo_ids'][request['desired_ammo']]]
        ready_frame = proofs[0]['source_frame'] if proofs else float('inf')
        continuously_blocked &= all(o['ammunition_gate_blocked'] for o in observations
                                    if request['source_frame'] < o['sequence'] < ready_frame)
    checks = {
        'each_force_reload_receipt_group_replayed': len(requests) == sum(len(v) for v in by_frame.values()),
        'every_request_blocks_actual_actor': all(r['ammunition_gate_blocked'] for r in requests),
        'selection_ack_keeps_actual_actor_blocked': all(e['ammunition_gate_blocked'] for e in acknowledgments),
        'reload_ui_revalidation_clears_only_ammunition_gate': all(not e['ammunition_gate_blocked'] for e in revalidations),
        'all_requests_have_selection_ack': len(requests) == len(acknowledgments),
        'all_requests_have_full_reload_revalidation': len(requests) == len(revalidations),
        'gate_remains_blocked_until_each_reload_proof': continuously_blocked,
        'no_native_inputs_or_shots': not actor.shots,
    }
    return {'requests': requests, 'selection_acknowledgments': acknowledgments,
            'reload_revalidations': revalidations, 'observations': observations,
            'excluded_single_key_or_unmapped_inputs': excluded, 'checks': checks,
            'complete_forced_reload_round_trip': len(requests) == 2 and all(checks.values()),
            'final_ammunition_status': feedback.status(), 'final_release_blockers': actor.release_blockers,
            'native_inputs_in_replay': 0, 'weapon_release_authorized': False,
            'limitations': ['Target lease in this replay is constructed from an actually visible enemy; historical target-selection policy is not tested.',
                            'Only the ammunition gate is tested. No aim candidate, trajectory solution, or shot is created.']}


def verified_keymap(capture, replay, frames, directory):
    if not capture['round_trip_ui_reload_complete'] or not replay['complete_forced_reload_round_trip']:
        raise ValueError('both complete native-recorded UI reload cycles and actual gate replay required')
    changes = capture['changes']
    if len(changes) != 2 or [c['to_ammo']['type'] for c in changes] != ['HE', 'AP']:
        raise ValueError('expected recorded AP to HE to AP experiment')
    builds = {str(f.get('game_version', '')).split(',')[-1] for f in frames}
    ships = {f['own_ship']['parameter_binding']['parameter_id'] for f in frames}
    if builds != {'13699633'} or ships != {4074714928}:
        raise ValueError('scope is the tested build and Schlieffen only')
    keymap = declared_keymap('13699633', 4074714928)
    for change in changes:
        expected = keymap['bindings'][change['to_ammo']['type']]
        group = change['preceding_input_group'] or {}
        if group.get('key') != expected['key'] or group.get('presses') != expected['presses']:
            raise ValueError('UI cycle not paired with expected recorded force-reload input')
    keymap.update(source='Observed number-row forced reload in bounded Schlieffen armour training', native_verified=True,
                  verification_evidence={'capture_id': capture['capture_id'], 'frames_sha256': capture['frames_sha256'],
                      'inputs_sha256': capture['inputs_sha256'], 'source': capture['source'],
                      'cycles': [{k: c[k] for k in ('sequence', 'from_ammo', 'to_ammo', 'ready', 'observed_reload_seconds')} for c in changes]},
                  verification_scope={'build': '13699633', 'ship': 'Schlieffen', 'ship_parameter_id': 4074714928,
                      'loadout': 'Only the loadout observed in this capture; no other ship/build or captain-skill timing extrapolation.',
                      'verified': ['Recorded double number-row key begins selected-ID change and a new full per-mount UI reload cycle.',
                                   'All four main mounts subsequently report READY with the requested selected ammo ID.'],
                      'not_verified': ['Projectile or impact ammunition identity', 'Single-key queued selection semantics',
                                       'Other ships, builds, loadouts, or remapped keys', 'Mid-reload switching']},
                  weapon_release_authorized=False)
    return keymap


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path)
    parser.add_argument('--output', type=Path, default=ROOT / 'output/ammunition-feedback-live-replay.json')
    parser.add_argument('--write-keymap', action='store_true')
    args = parser.parse_args()
    directory = args.capture.resolve()
    summary = json.loads((directory / 'ammo-trial-summary.json').read_text(encoding='utf-8'))
    if not summary.get('completed'):
        raise ValueError('only a completed archived capture may issue the verified live keymap/report')
    schema = json.loads((ROOT / 'assets/ui/13699633/weapon-ui-schema.json').read_text(encoding='utf-8'))
    frames, inputs = read_capture(directory)
    capture = analyze_capture(directory, schema)
    keymap = declared_keymap(str(frames[0]['game_version']).split(',')[-1], frames[0]['own_ship']['parameter_binding']['parameter_id'])
    replay = replay_frames(frames, inputs, schema, keymap)
    report = {'capture_id': directory.name, 'capture_analysis': capture, 'feedback_replay': replay,
              'source_sha256': {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in
                    [ROOT / 'wows_autopilot/ammunition_feedback.py', ROOT / 'wows_autopilot/combat_loop.py',
                     ROOT / 'wows_autopilot/main_weapon_executor.py']},
              'native_inputs_in_replay': 0, 'weapon_release_authorized': False}
    if args.write_keymap:
        verified = verified_keymap(capture, replay, frames, directory)
        keymap_path = ROOT / 'assets/ui/13699633/schlieffen-ammunition-keymap.json'
        keymap_path.write_text(json.dumps(verified, ensure_ascii=False, indent=2), encoding='utf-8')
        report['verified_keymap_path'] = str(keymap_path.relative_to(ROOT))
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'capture_id': directory.name, 'checks': replay['checks'],
                      'ready_frames': [e['source_frame'] for e in replay['reload_revalidations']],
                      'keymap_written': args.write_keymap, 'native_inputs': 0}))


if __name__ == '__main__':
    main()
