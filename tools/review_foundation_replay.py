"""Audit saved offline CombatLoop reports, without running the client or a controller.

Physical poses are historical. A fixed requested side is not evidence that the
recorded hull, turrets, or counterfactual future trajectory kept that side.
"""
import hashlib
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')


def signed(angle):
    return (angle + 180) % 360 - 180


def side_of(angle, deadband=5):
    angle = signed(angle)
    if abs(angle) <= deadband or abs(angle) >= 180 - deadband:
        return None
    return 1 if angle > 0 else -1


def bearing(a, b):
    return math.degrees(math.atan2(b['x'] - a['x'], b['n'] - a['n'])) % 360


def audit_case(report, root=ROOT, mounts=None):
    rows = report.get('rows', [])
    source = root / report['source']
    source_ok = source.is_file() and hashlib.sha256(source.read_bytes()).hexdigest() == report['source_sha256']
    checks = {
        'nonempty_replay': bool(rows),
        'source_hash_unchanged': source_ok,
        'completed_without_error': report.get('failure') is None,
        'row_count_consistent': report.get('processed_frames') == len(rows),
        'no_client_inputs': report.get('client_inputs') == 0,
        'no_native_input_backend': report.get('native_input_backend_created') is False,
        'main_target_matches_global_owner': all(r['main_order']['target_id'] == r['focus'] for r in rows),
        'no_weapon_release_authority': all(r['main_order'].get('weapon_release_authorized') is False and r['secondary_order'].get('weapon_release_authorized') is False for r in rows),
        'removed_target_not_selected': all(str(r['focus']) not in {str(x) for x in r.get('confirmed_removed', [])} for r in rows),
        'explicit_evidence_kind': report.get('evidence_kind') in ('recorded_frames', 'counterfactual_from_recorded_frames'),
        'counterfactual_events_not_labelled_historical': not any(e['kind'].startswith('counterfactual_') for e in report.get('events', [])) or report.get('evidence_kind') == 'counterfactual_from_recorded_frames',
        'partial_capture_has_explicit_end': len(rows) == report.get('source_frames') or any(e['kind'] in ('counterfactual_window_end', 'observed_own_dead') for e in report.get('events', [])),
        'sector_exception_requires_immediate_response': all(not r.get('diagnostics', {}).get('emergencySectorException') or (
            r['strategy'].get('mainResponseFeasible') is True and str(r['strategy'].get('forcedTarget')) == str(r['tactical']['target'])) for r in rows),
    }
    decisions = [r for r in rows if r.get('refreshed')]
    switches = []
    strategic_switches = []
    side_switches = []
    geometry = []
    previous = None
    for row in decisions:
        if previous and row['focus'] != previous['focus']:
            switches.append({'t': row['t'], 'from': previous['focus'], 'to': row['focus'], 'goal': row['strategy']['goal']})
        if previous and row['tactical']['target'] != previous['tactical']['target']:
            strategic_switches.append({'t': row['t'], 'from': previous['tactical']['target'], 'to': row['tactical']['target'], 'goal': row['strategy']['goal']})
        if previous and row['tactical']['side'] != previous['tactical']['side']:
            side_switches.append({'t': row['t'], 'from': previous['tactical']['side'], 'to': row['tactical']['side']})
        previous = row
        target = next((e for e in row['enemies'] if str(e['id']) == str(row['tactical']['target'])), None)
        if target is None:
            continue
        own, tactical = row['own'], row['tactical']
        azimuth = bearing(own, target)
        relative = signed(azimuth - own['h'])
        intended = tactical['side']
        static_heading = azimuth - intended * tactical['angle'] if tactical['mode'] == 'track' else tactical['heading']
        heading_relative = signed(azimuth - static_heading)
        observed_side, heading_side = side_of(relative), side_of(heading_relative)
        bank = row.get('recorded_mount_states')
        barrel_sides = {'port': 0, 'starboard': 0, 'axis': 0}
        if bank is not None and mounts is not None:
            for state, mount in zip(bank, mounts):
                if state.get('available') is False:
                    continue
                side = side_of(state['yaw'] + mount['base'])
                barrel_sides['starboard' if side == 1 else 'port' if side == -1 else 'axis'] += mount['barrels']
        geometry.append({
            't': row['t'], 'target': target['id'], 'phase': row['strategy'].get('phase'),
            'mode': tactical['mode'], 'intended_side': intended,
            'recorded_target_relative_deg': relative,
            'recorded_target_side': observed_side,
            'recorded_target_disagrees_with_intent': observed_side is not None and observed_side != intended,
            'static_target_at_requested_heading_relative_deg': heading_relative,
            'static_target_at_requested_heading_side': heading_side,
            'requested_heading_disagrees_with_intent': heading_side is not None and heading_side != intended,
            'emergency_current_bearing_exception': row.get('diagnostics', {}).get('emergencySectorException', False),
            'main_hold_reason': row.get('diagnostics', {}).get('mainHoldReason'),
            'recorded_turret_barrels_by_side': barrel_sides if bank is not None and mounts is not None else None,
            'range_km': math.hypot(target['x'] - own['x'], target['n'] - own['n']),
            'same_direction_observed': abs(signed(own['h'] - target['h'])) <= 30,
            'recorded_speed_knots': own['speed'],
            'proposed_telegraph': row['suggested_controls']['telegraph'],
            'recorded_telegraph': row['recorded_controls']['telegraph'],
        })
    mismatch = [g for g in geometry if g['recorded_target_disagrees_with_intent']]
    proposed_mismatch = [g for g in geometry if g['requested_heading_disagrees_with_intent'] and g['phase'] == 'combat']
    lower_gear = [r for r in decisions if r['suggested_controls']['telegraph'] < r['recorded_controls']['telegraph']]
    same_direction = [g for g in geometry if g['same_direction_observed'] and g['recorded_speed_knots'] > 5]
    return {
        'id': report['id'], 'title': report['title'], 'evidence_kind': report['evidence_kind'],
        'source': report['source'], 'source_sha256': report['source_sha256'],
        'checks': checks, 'integration_checks_passed': all(checks.values()),
        'source_frames': report['source_frames'], 'processed_frames': len(rows),
        'decision_updates': len(decisions), 'target_switches': switches, 'strategic_target_switches': strategic_switches,
        'target_switch_semantics': 'target_switches is executable preparation focus including holds; strategic_target_switches is durable tactical target intent.',
        'intent_side_switches': side_switches,
        'events': report['events'],
        'sector_audit': {
            'geometry_samples': len(geometry), 'recorded_pose_disagrees_with_intent': len(mismatch),
            'combat_requested_heading_static_side_disagrees': len(proposed_mismatch),
            'recorded_mount_samples_available': sum(g['recorded_turret_barrels_by_side'] is not None for g in geometry),
            'emergency_current_bearing_exception_updates': sum(g['emergency_current_bearing_exception'] for g in geometry),
            'ordinary_sector_hold_updates': sum(g['main_hold_reason'] == 'target_outside_committed_sector' for g in geometry),
            'physical_sector_maintenance_verified': False,
            'examples': proposed_mismatch[:4],
            'interpretation': 'Recorded hull/turrets did not execute these proposals. Static requested-heading comparison is a diagnostic, not a closed-loop future firing-sector proof. Unchanged side metadata alone cannot establish sector maintenance.',
        },
        'lower_telegraph_than_recorded_updates': len(lower_gear),
        'first_lower_telegraph': {'t': lower_gear[0]['t'], 'recorded': lower_gear[0]['recorded_controls'], 'suggested': lower_gear[0]['suggested_controls']} if lower_gear else None,
        'recorded_self_max_speed_knots': max((r['own']['speed'] for r in rows), default=0),
        'same_direction_moving_window': {'first_t': same_direction[0]['t'], 'last_t': same_direction[-1]['t'], 'samples': len(same_direction)} if same_direction else None,
        'geometry': geometry,
    }


def review(root=ROOT):
    model = json.loads((root / 'output/board-planner-input.json').read_text('utf-8'))['model']
    reports = [json.loads(p.read_text('utf-8')) for p in sorted((root / 'output/foundation-replay').glob('*.json'))]
    cases = [audit_case(r, root, model['mounts']) for r in reports]
    by_id = {r['id']: r for r in cases}
    coverage = [
        {'requirement': '持续追击单目标', 'case': 'single-contact', 'evidence': '真实记录后段同向航行；整体同时包含迎面接近。目标持续性可审，建议动作造成的追击轨迹尚未验证。', 'status': 'partial_recorded_evidence'},
        {'requirement': '风险逼近时减速控制距离', 'case': 'single-contact', 'additional_case': 'close-battleship', 'evidence': '可审建议降挡及触发时机。近战列舰专例中自舰原记录停船，不能称为观察到减速成功。', 'status': 'proposal_only_no_executed_outcome'},
        {'requirement': '连续消灭后选择下一个目标及赶路', 'case': 'kills-to-transit', 'evidence': '原记录没有确认击沉；使用显式注入确认移除并把剩余目标放远的反事实分支。', 'status': 'counterfactual_branch_only'},
        {'requirement': '近距带雷小船紧急处理', 'case': 'point-blank-dd', 'additional_case': 'three-class', 'evidence': '真实岛风最低约6.50 km；1.8 km分支为人工改距，在原记录失去该目标时终止，不把消失当击沉。', 'status': 'recorded_7km_contact_plus_counterfactual_1p8km'},
    ]
    expected = {'single-contact', 'close-battleship', 'moving-multitarget', 'three-class', 'kills-to-transit', 'point-blank-dd'}
    result = {
        'schema': 1, 'offline_only': True,
        'all_integration_checks_passed': expected <= by_id.keys() and all(c['integration_checks_passed'] for c in cases),
        'expected_cases_present': expected <= by_id.keys(), 'cases': cases, 'coverage': coverage,
        'limitations': [
            'Historical open-loop replay checks decisions on recorded states; it does not validate resulting paths, damage, torpedo evasion, kills, or victory.',
            'Opposite recorded side can reflect unexecuted proposals. Opposite side at a requested fixed heading also needs explicit sector accounting in the planner.',
            'Gun-index and yaw interpretation remains offline-only and unverified in the client.',
        ],
    }
    out = root / 'output/foundation-replay-audit.json'
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    merged = [{k: r[k] for k in ('id', 'title', 'evidence_kind', 'source', 'source_sha256', 'processed_frames', 'failure', 'foundation_calls', 'bank_audit', 'events')} for r in reports]
    (root / 'output/foundation-replay-summary.json').write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding='utf-8')
    return result


if __name__ == '__main__':
    result = review()
    print(json.dumps({'integration_checks_passed': result['all_integration_checks_passed'], 'cases': [
        {k: c[k] for k in ('id', 'processed_frames', 'target_switches', 'intent_side_switches', 'sector_audit')} for c in result['cases']
    ]}, ensure_ascii=False))
    raise SystemExit(0 if result['all_integration_checks_passed'] else 1)
