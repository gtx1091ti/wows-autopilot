"""Read-only inventory of ammunition selection and gun UI evidence in archives.

Co-occurrence is reported as a candidate association, never as proof that a
queued selection is loaded or that a particular key forces a reload.
"""
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')


def rows(frame, name):
    raw = frame.get('components', {}).get('global', {}).get(name, [])
    return [r for r in raw if isinstance(r, dict) and isinstance(r.get('data'), dict)] if isinstance(raw, list) else []


def key(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def counts(counter):
    return [{'value': json.loads(k), 'count': n} for k, n in counter.most_common()]


def inspect(source, expected_hash, schema):
    raw_hash = hashlib.sha256()
    frame_count = api_frames = ui_frames = unequal = active_main = mismatches = 0
    api = Counter(); ui = Counter(); associations = Counter(); gun_states = Counter(); force_reload = Counter()
    api_changes = []; ui_changes = []; unequal_examples = []; reload_events = []; switch_examples = []
    previous = None
    states_by_id = {}
    names = {v: k for k, v in schema['gun_states'].items()}
    all_ready = any_reload = switching_frames = 0
    for line in source.open('rb'):
        raw_hash.update(line)
        try:
            frame = json.loads(line)
        except (ValueError, UnicodeDecodeError):
            continue
        if not isinstance(frame, dict) or not isinstance(frame.get('own_ship'), dict):
            continue
        frame_count += 1
        own = frame['own_ship']; fire = own.get('fire_control') or {}
        selected_id = fire.get('selected_ammo_ids', {}).get('main')
        params = fire.get('ammo_parameters', {}).get('main') or {}
        if not isinstance(params, dict):
            params = {}
        ammo_type, parameter_id = params.get('ammoType'), params.get('id')
        valid_api = type(selected_id) is int and selected_id > 0 and parameter_id == selected_id and ammo_type in ('AP', 'HE', 'SAP')
        if selected_id is not None:
            api_frames += 1
        if selected_id is not None and parameter_id != selected_id:
            mismatches += 1
        api[key({'selectedAmmoId': selected_id, 'parameterAmmoId': parameter_id, 'ammoType': ammo_type})] += 1
        own_rows = [r['data'] for r in rows(frame, 'selfVehicle') if r.get('entity_id') == own.get('uiId')]
        self_data = own_rows[0] if len(own_rows) == 1 else {}
        current, following, selected_weapon = (self_data.get(n) for n in ('selectedAmmo', 'selectedNextAmmo', 'selectedWeapon'))
        valid_ui = type(current) is int and type(following) is int and type(selected_weapon) is int
        if valid_ui:
            ui_frames += 1
        if selected_weapon == 0:
            active_main += 1
        signature = {'selectedWeapon': selected_weapon, 'selectedAmmo': current, 'selectedNextAmmo': following}
        ui[key(signature)] += 1
        point = {'source_frame': frame.get('sequence'), 'clock': frame.get('game_clock'), **signature,
                 'selectedAmmoId': selected_id, 'parameterAmmoId': parameter_id, 'ammoType': ammo_type}
        if valid_api and valid_ui and selected_weapon == 0:
            associations[key({**signature, 'selectedAmmoId': selected_id, 'ammoType': ammo_type})] += 1
        if valid_ui and selected_weapon == 0 and current != following:
            unequal += 1
            if len(unequal_examples) < 8:
                unequal_examples.append(point)
        context = (frame.get('session'), frame.get('battle_serial'), frame.get('game_version'),
                   own.get('uiId'), own.get('parameter_binding', {}).get('parameter_id'))
        if previous and previous['context'] != context:
            previous = None; states_by_id = {}
        if previous:
            if valid_api and previous['valid_api'] and selected_id != previous['point']['selectedAmmoId']:
                api_changes.append({'previous': previous['point'], 'current': point})
            if (valid_ui and previous['valid_ui'] and selected_weapon == previous['point']['selectedWeapon'] == 0 and
                    (current != previous['point']['selectedAmmo'] or following != previous['point']['selectedNextAmmo'])):
                ui_changes.append({'previous': previous['point'], 'current': point})
        guns = [r['data'] for r in rows(frame, 'gun') if r['data'].get('type') == schema['weapon_types']['ARTILLERY']]
        ready = []
        switching = False
        for gun in guns:
            state = gun.get('state'); ident = gun.get('id')
            name = names.get(state, 'UNKNOWN')
            gun_states[key({'stateCode': state, 'stateName': name})] += 1
            ready.append(state == schema['gun_states']['READY'])
            if name == 'SWITCHING_AMMO':
                switching = True
                if len(switch_examples) < 8:
                    switch_examples.append({**point, 'ui_gun_id': ident})
            if ident in states_by_id and states_by_id[ident] != state and name in ('RELOAD', 'READY', 'SWITCHING_AMMO'):
                if len(reload_events) < 40:
                    reload_events.append({'source_frame': frame.get('sequence'), 'clock': frame.get('game_clock'),
                        'ui_gun_id': ident, 'previous': names.get(states_by_id[ident], 'UNKNOWN'), 'current': name,
                        'selectedAmmoId': selected_id, 'ammoType': ammo_type})
            if type(ident) is int:
                states_by_id[ident] = state
        all_ready += bool(ready) and all(ready)
        any_reload += any(g.get('state') == schema['gun_states']['RELOAD'] for g in guns)
        switching_frames += switching
        weapon_rows = [r['data'] for r in rows(frame, 'weapon') if r['data'].get('type') == schema['weapon_types']['ARTILLERY']]
        force_reload[key({'canForceReload': weapon_rows[0].get('canForceReload') if len(weapon_rows) == 1 else None,
                          'weaponState': weapon_rows[0].get('state') if len(weapon_rows) == 1 else None})] += 1
        previous = {'context': context, 'point': point, 'valid_api': valid_api, 'valid_ui': valid_ui}
    digest = raw_hash.hexdigest()
    return {'source': str(source.relative_to(ROOT)), 'sha256': digest, 'matches_prior_inventory_sha256': digest == expected_hash,
        'frames': frame_count, 'api_identity_frames': api_frames, 'ui_selection_frames': ui_frames, 'main_weapon_selected_frames': active_main,
        'api_id_parameter_mismatches': mismatches, 'api_observations': counts(api), 'ui_observations': counts(ui),
        'main_active_candidate_associations': counts(associations),
        'api_ammo_identity_changes': api_changes, 'main_ui_selection_changes': ui_changes,
        'main_current_next_unequal_frames': unequal, 'main_current_next_unequal_examples': unequal_examples,
        'main_gun_states': counts(gun_states), 'all_main_guns_ready_frames': all_ready, 'any_main_gun_reload_frames': any_reload,
        'switching_ammo_frames': switching_frames, 'switching_ammo_examples': switch_examples,
        'main_reload_transition_examples': reload_events, 'main_can_force_reload_observations': counts(force_reload)}


def main():
    inventory_path = ROOT/'output/combat-record-inventory.json'
    inventory = json.loads(inventory_path.read_text(encoding='utf-8'))
    schema_path = ROOT/'assets/ui/13699633/weapon-ui-schema.json'
    schema = json.loads(schema_path.read_text(encoding='utf-8'))
    reports = [inspect(ROOT/r['source'], r['sha256'], schema) for r in inventory]
    combined_api = Counter(); combined_ui = Counter(); associations = Counter(); force_reload = Counter(); gun_states = Counter()
    for report in reports:
        for counter, field in ((combined_api, 'api_observations'), (combined_ui, 'ui_observations'),
                               (associations, 'main_active_candidate_associations'), (force_reload, 'main_can_force_reload_observations'),
                               (gun_states, 'main_gun_states')):
            for row in report[field]:
                counter[key(row['value'])] += row['count']
    summary = {'source_files': len(reports), 'frames': sum(r['frames'] for r in reports),
        'all_source_hashes_unchanged': all(r['matches_prior_inventory_sha256'] for r in reports),
        'api_identity_frames': sum(r['api_identity_frames'] for r in reports),
        'ui_selection_frames': sum(r['ui_selection_frames'] for r in reports),
        'main_weapon_selected_frames': sum(r['main_weapon_selected_frames'] for r in reports),
        'api_id_parameter_mismatches': sum(r['api_id_parameter_mismatches'] for r in reports),
        'api_ammo_identity_changes': sum(len(r['api_ammo_identity_changes']) for r in reports),
        'main_ui_selection_changes': sum(len(r['main_ui_selection_changes']) for r in reports),
        'main_current_next_unequal_frames': sum(r['main_current_next_unequal_frames'] for r in reports),
        'switching_ammo_frames': sum(r['switching_ammo_frames'] for r in reports),
        'all_main_guns_ready_frames': sum(r['all_main_guns_ready_frames'] for r in reports),
        'any_main_gun_reload_frames': sum(r['any_main_gun_reload_frames'] for r in reports),
        'api_observations': counts(combined_api), 'ui_observations': counts(combined_ui),
        'main_active_candidate_associations': counts(associations), 'main_can_force_reload_observations': counts(force_reload),
        'main_gun_states': counts(gun_states)}
    report = {'schema': 1, 'client_inputs': 0, 'probe_started_or_modified': False,
        'inventory_source_sha256': hashlib.sha256(inventory_path.read_bytes()).hexdigest(),
        'ui_schema_sha256': hashlib.sha256(schema_path.read_bytes()).hexdigest(),
        'summary': summary, 'files': reports,
        'interpretation': {'cooccurrence_is_not_a_validated_ammo_enum_mapping': True,
            'input_key_semantics_verified': False, 'current_vs_next_loaded_semantics_verified': False,
            'force_reload_acknowledgment_verified': False,
            'missing_evidence': ['time-bound selection versus force-reload input record',
                'distinct AP/HE current/next transitions joined to the main ammunition API',
                'per-mount post-change reload and loaded-ammunition evidence'],
            'readiness_only': 'Existing READY/RELOAD observations can describe main readiness but cannot by themselves validate new ammunition loading.'}}
    (ROOT/'output/ammunition-evidence-inventory.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if not summary['all_source_hashes_unchanged']:
        raise SystemExit('A telemetry source differs from the prior inventory; interpretation requires review.')


if __name__ == '__main__':
    main()
