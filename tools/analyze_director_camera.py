"""Read-only analysis of bounded strategic-provider camera trial evidence."""
import argparse
from collections import Counter
import hashlib
import json
from math import hypot
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]


def stats(values):
    if not values:
        return None
    values = sorted(values)
    return {'count': len(values), 'min': values[0], 'median': median(values),
            'p95': values[round((len(values)-1)*.95)], 'max': values[-1]}


def read_lines(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def analyze(directory):
    directory = Path(directory)
    events_path = directory / 'director-training.jsonl'
    frames_path = directory / 'director-frames.jsonl'
    events, frames = read_lines(events_path), read_lines(frames_path)
    summary = json.loads((directory / 'director-training-summary.json').read_text(encoding='utf-8'))
    by_kind = {kind: [e for e in events if e['kind'] == kind] for kind in {e['kind'] for e in events}}
    aims, mouse = by_kind.get('aim', []), by_kind.get('mouse', [])
    strategic = by_kind.get('director_strategy', [])
    phases, acquisition = by_kind.get('camera_phase', []), by_kind.get('acquisition', [])
    trajectories = [a for a in aims if a['cadence']['state'] == 'new_preaim_trajectory']
    norms = [hypot(*a['error_ui_pixels']) for a in aims]
    bad = [i for i, n in enumerate(norms) if n > 4.]
    settled_index = (bad[-1]+1 if bad else 0) if aims else None
    if settled_index is not None and settled_index >= len(aims):
        settled_index = None
    tail = aims[settled_index:] if settled_index is not None else []
    acquire_start = next((e['game_clock'] for e in phases if e['phase'] == 'acquire'), None)
    lock_start = next((e['game_clock'] for e in phases if e['phase'] == 'aim'), None)
    offset = (trajectories[0]['cadence']['started_at']-trajectories[0]['at']) if trajectories else None
    # The mouse log is emitted after successful actor input. Acquisition emits
    # trajectory and completed-key events, but does not log each mouse packet.
    trajectory_reports = []
    for i, a in enumerate(trajectories):
        start = a['cadence']['started_at']
        end = trajectories[i+1]['cadence']['started_at'] if i+1 < len(trajectories) else float('inf')
        packets = [m for m in mouse if start <= m['monotonic'] < end]
        signs = [[(m['delta'][axis] > 0) - (m['delta'][axis] < 0) for m in packets if m['delta'][axis]] for axis in (0, 1)]
        flips = [sum(x != y for x, y in zip(values, values[1:])) for values in signs]
        trajectory_reports.append({'generation': a['cadence']['generation'], 'game_clock': a['at'],
            'duration_planned_s': a['cadence']['duration_seconds'],
            'starting_error_ui_pixels': a['error_ui_pixels'], 'starting_error_norm_ui_pixels': hypot(*a['error_ui_pixels']),
            'planned_displacement_counts': a['cadence']['base_displacement_counts'],
            'confirmed_actor_packets': len(packets),
            'confirmed_actor_displacement_counts': [sum(m['delta'][axis] for m in packets) for axis in (0, 1)],
            'nonzero_direction_reversals_xy': flips,
            'packet_interval_s': stats([b['monotonic']-a['monotonic'] for a, b in zip(packets, packets[1:])])})
    lease_errors = []
    frame_clocks = {f['sequence']: f['game_clock'] for f in frames}
    for row in strategic:
        p, lease = row['proposal'], row['training_lease']
        for field, other in [('sourceSequence', 'source_sequence'), ('issuedAt', 'issued_at'), ('expiresAt', 'expires_at')]:
            if p[field] != lease[other]:
                lease_errors.append({'source': p['sourceSequence'], 'field': field})
        if p['execution']['fireTarget'] != lease['target_id'] or p['tactical']['side'] != lease['side']:
            lease_errors.append({'source': p['sourceSequence'], 'field': 'target_or_side'})
        fingerprint = hashlib.sha256(json.dumps(p, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
        if fingerprint != lease['proposal_sha256']:
            lease_errors.append({'source': p['sourceSequence'], 'field': 'proposal_sha256'})
        if (frame_clocks.get(p['sourceSequence']) != lease['source_game_clock'] or
                lease['effective_expires_at'] > lease['source_game_clock'] + 1.5):
            lease_errors.append({'source': p['sourceSequence'], 'field': 'original_source_clock_or_expiry'})
    parts = Counter(a['lead']['aim_part'] for a in aims)
    poses = [a['lead']['impact_selection']['impact_pose'] for a in aims]
    source_current = {path: {'recorded': sha, 'current': hashlib.sha256((ROOT / path).read_bytes()).hexdigest()}
                      for path, sha in summary['source_hashes'].items()}
    evidence_keys = Counter()
    for e in acquisition:
        if e['route'] in ('zoom_in', 'zoom_out', 'zoom_in_after_wide_trajectory'):
            evidence_keys['shift'] += 1
        if e['route'] == 'confirm_scope_lock':
            evidence_keys['x'] += 1
    first_settled = tail[0] if tail else None
    return {'capture_id': directory.name, 'summary': summary,
        'evidence_sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (events_path, frames_path)},
        'event_counts': dict(Counter(e['kind'] for e in events)),
        'strategy': {'unique_targets': sorted({r['proposal']['execution']['fireTarget'] for r in strategic}, key=str),
            'unique_sides': sorted({r['proposal']['tactical']['side'] for r in strategic}, key=str),
            'unique_tactical_relations': [list(v) for v in sorted({(r['proposal']['tactical']['mode'], r['proposal']['tactical']['angle'], r['proposal']['tactical']['gear']) for r in strategic})],
            'unique_accepted_focuses': sorted({r['focus_id'] for r in by_kind.get('tactical_decision', [])}, key=str),
            'unique_aim_targets': sorted({a['lead']['target_id'] for a in aims}, key=str),
            'strategy_and_aim_target_ids_agree': {str(a['lead']['target_id']) for a in aims} ==
                                               {r['proposal']['execution']['fireTarget'] for r in strategic},
            'proposal_refresh_interval_s': stats([b['proposal']['issuedAt']-a['proposal']['issuedAt'] for a, b in zip(strategic, strategic[1:])]),
            'lease_source_or_target_mismatches': lease_errors,
            'navigation_was_reserved': bool(summary['scope_budget']['reserved']['navigation_inputs'])},
        'timeline': {'phases': phases, 'acquisition_events': acquisition,
            'acquisition_to_verified_scope_lock_s': lock_start-acquire_start if lock_start is not None and acquire_start is not None else None,
            'verified_lock_to_first_preaim_s': aims[0]['at']-lock_start if aims and lock_start is not None else None,
            'first_preaim_to_stable_deadband_s': first_settled['at']-aims[0]['at'] if first_settled else None,
            'acquisition_to_stable_deadband_s': first_settled['at']-acquire_start if first_settled and acquire_start is not None else None,
            'first_stable_deadband_observation_game_clock': first_settled['at'] if first_settled else None,
            'motion_warmup_events': [e for e in by_kind.get('acquisition_motion', []) if e['state'] == 'warming_motion_history'],
            'rejected_acquisition_measurements': [e for e in by_kind.get('acquisition_motion', []) if e['state'] == 'acquisition_motion_unavailable'],
            'explanation': 'Wide trajectory completes, one scope key is confirmed, native lock is verified, valid structural history then enables direct preaim. Camera-mode transition measurements were rejected rather than used for steering.'},
        'aim': {'observations': len(aims), 'cadence_states': dict(Counter(a['cadence']['state'] for a in aims)),
            'new_trajectory_intervals_s': [b['at']-a['at'] for a, b in zip(trajectories, trajectories[1:])],
            'trajectories': trajectory_reports,
            'stable_tail_error_ui_pixels': stats([hypot(*a['error_ui_pixels']) for a in tail]),
            'stable_tail_duration_s': tail[-1]['at']-tail[0]['at'] if tail else None,
            'final_error_ui_pixels': aims[-1]['error_ui_pixels'] if aims else None,
            'all_part_selections': dict(parts), 'range_km': stats([p['range_km'] for p in poses]),
            'aspect_degrees': stats([p['aspect_degrees'] for p in poses]),
            'structure_selection_matches_user_rule': bool(poses) and all(a['lead']['aim_part'] == 'superstructure' and
                a['lead']['impact_selection']['target_kind'] == 'Battleship' and p['range_km'] < 16 and p['aspect_degrees'] < 45
                for a, p in zip(aims, poses)),
            'projection_held_out_error_ui_pixels': stats([a['measurement']['held_out_height_point_error_ui_pixels'] for a in aims]),
            'flight_time_seconds': stats([a['lead']['flight_time_s'] for a in aims]),
            'observation_interval_s': stats([b['at']-a['at'] for a, b in zip(aims, aims[1:])]),
            'no_observed_actor_direction_reversals': all(not any(t['nonzero_direction_reversals_xy']) for t in trajectory_reports),
            'no_actor_packets_after_settling': bool(first_settled) and all(m['monotonic'] < first_settled['at']+offset for m in mouse),
            'smoothness_scope': 'Packet timing and absence of repeated reversal support stable actuator behavior in this stationary trial; no screen video/perceptual smoothness measurement was recorded.',
            'pixel_units': 'Internal 1920x1080 UI reference coordinates, not physical 3840x2160 desktop pixels.'},
        'input_evidence': {'confirmed_main_actor_mouse_packets': len(mouse),
            'confirmed_main_actor_displacement_counts': [sum(m['delta'][i] for m in mouse) for i in (0, 1)],
            'acquisition_trajectory_count': sum(e['route'] in ('track_wide', 'turn_wide') for e in acquisition),
            'acquisition_mouse_packet_count': None, 'total_mouse_packet_count': None,
            'completed_key_calls_inferred_from_post_success_route_events': dict(evidence_keys),
            'key_evidence_scope': 'Successful acquisition route events follow return from key_pulse; independent per-SendInput key receipts were not archived.',
            'missing_logging': 'Acquisition mouse packets bypass MainWeaponExecutor.mouse events. Do not label 56 actor packets as the total camera input count.',
            'fire_events': len(summary['shots']), 'navigation_reservations': summary['scope_budget']['reserved']['navigation_inputs']},
        'source_hashes': source_current,
        'source_hashes_still_match': all(v['recorded'] == v['current'] for v in source_current.values()),
        'limitations': ['One stationary target, stopped own ship, one scope acquisition, no target switching.',
            'No shots, navigation, secondary selection, or complete battle was tested.',
            'First preaim required one small second correction; it did not land inside deadband in a single stroke.',
            'About two seconds of structural motion-history warmup remained after lock; this is a latency issue to assess separately.',
            'Flight-time readings changed as the reticle moved. Stationary-target success does not validate moving-target intercept timing.',
            'Acquisition per-packet logging is absent; total native camera packet count is unknown.'],
        'weapon_release_authorized': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path)
    parser.add_argument('--output', type=Path, default=ROOT / 'output/director-camera-live-review.json')
    args = parser.parse_args()
    report = analyze(args.capture)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'capture': report['capture_id'], 'targets': report['strategy']['unique_targets'],
                     'sides': report['strategy']['unique_sides'], 'aim_observations': report['aim']['observations'],
                     'trajectory_count': len(report['aim']['trajectories']),
                     'stable_tail_error': report['aim']['stable_tail_error_ui_pixels'],
                     'hashes_match': report['source_hashes_still_match']}))


if __name__ == '__main__':
    main()
