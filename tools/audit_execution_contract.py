"""Verify replay claims against current source files and per-frame records."""
from collections import Counter
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
load = lambda p: json.loads((ROOT/p).read_text(encoding='utf-8'))


def audit():
    review = load('output/execution-contract-review.json')
    checks = []
    def check(name, condition):
        checks.append({'name': name, 'passed': bool(condition)})
    check('current completed replay report', review.get('status') == 'completed' and review.get('passed'))
    check('zero client input and no native backend', review.get('client_inputs') == 0 and review.get('native_backend_constructed') is False)
    check('sources unchanged during run', review.get('implementation_unchanged_during_run'))
    for path, expected in review.get('implementation_hashes', {}).items():
        check('current implementation: '+path, hashlib.sha256((ROOT/path).read_bytes()).hexdigest() == expected)
    totals = Counter()
    for summary in review['recorded_lanes']:
        lane = load('output/execution-contract/'+summary['name']+'.json')
        check(summary['name']+' complete source replay', lane['processed_frames'] == lane['selected_frames'] == lane['source_frames'] and not lane['replay_truncated_by_request'])
        check(summary['name']+' immutable source', hashlib.sha256((ROOT/lane['source']).read_bytes()).hexdigest() == lane['source_sha256'])
        check(summary['name']+' coordinator owns only global main target', all(r['global_target'] == r['main_order_target'] for r in lane['rows']))
        check(summary['name']+' no release fabricated', all(r['input_sent'] is False and r['weapon_release_authorized'] is False and r['main_solution_valid'] is not True for r in lane['rows']))
        check(summary['name']+' previews never submitted', all(e['submitted'] is False for e in lane['recording_io_events']))
        check(summary['name']+' request projection only for global target with matching lock', all(
            not r['projection_requested'] or r['global_target'] is not None and r['global_target'] == r['recorded_lock_target'] for r in lane['rows']))
        check(summary['name']+' summary matches per-frame states', dict(Counter(r['main_preparation_state'] for r in lane['rows'])) == lane['states'])
        totals.update(lane['states'])
    check('both expected recorded captures present', {r['name'] for r in review['recorded_lanes']} == {'three-class', 'moving-multitarget'})
    ack = review['synthetic_shared_dispatch']
    check('shared synthetic dispatcher uses feedback without enabling real input', ack['foundation_provider_attached_throughout'] and ack['single_input_per_second_verified'] and ack['client_inputs'] == 0)
    check('synthetic navigation is timestamped one second apart', [r['t'] for r in ack['rows'] if r['submitted']] == [0, 1, 2])
    check('unconfirmed input is not acknowledged', review['synthetic_control_ack']['unacknowledged_control_rejected'] and review['synthetic_support_ack']['unacknowledged_request_suppressed'])
    salvo = review['synthetic_salvo_dispatch']
    check('one reservation can dispatch the declared double click', salvo['complete']['reservation_count'] == 1 and salvo['complete']['mouse_downs'] == salvo['complete']['mouse_ups'] == 2)
    check('partial deadline failure is retained rather than retried', salvo['expired_between_clicks']['reservation_count'] == 1 and salvo['expired_between_clicks']['partial_input_preserved'])
    check('all guarded public paths still reject foundation input', len(review['foundation_guards']['rejected_entry_points']) == 5 and not review['foundation_guards']['recording_io_events'])
    check('real firing and navigation acceptance remain unproven', review['real_firing_acceptance'] is False and review['real_navigation_acceptance'] is False)
    result = {'schema': 1, 'passed': all(c['passed'] for c in checks), 'checks': checks, 'client_inputs': 0,
        'recorded_preparation_states': dict(totals),
        'scope': 'Full historical preparation/preview and separately labeled synthetic dispatch; no response of the real client or new hit rate is established.'}
    (ROOT/'output/execution-contract-audit.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return result


if __name__ == '__main__':
    result = audit()
    print(json.dumps({'passed': result['passed'], 'checks': len(result['checks']), 'states': result['recorded_preparation_states'],
                      'failures': [c for c in result['checks'] if not c['passed']], 'client_inputs': 0}))
    if not result['passed']:
        raise SystemExit(1)
