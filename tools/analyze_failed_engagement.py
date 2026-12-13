"""Read-only causal diagnosis of the saved two-threat synthetic failure."""
import hashlib
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def signed(a):
    return (a + 180) % 360 - 180


def analyze(path):
    payload = path.read_bytes()
    report = json.loads(payload)
    case = next(c for c in report['results'] if c['scene']['id'] == 'dd-with-opposite-bb-32')
    snapshots = []
    for row in case['rows']:
        if row['t'] != row['assessmentAt']:
            continue
        own = row['own']
        contacts = []
        for e in row['enemies']:
            bearing = math.degrees(math.atan2(e['x']-own['x'], e['n']-own['n'])) % 360
            a = next((a for a in row.get('threatAssessments', []) if a['id'] == e['id']), {})
            contacts.append({
                'id': e['id'], 'visible': e['visible'],
                'range_km': math.hypot(e['x']-own['x'], e['n']-own['n']),
                'bearing_deg': bearing, 'relative_to_own_bow_deg': signed(bearing-own['h']),
                'enemy_heading_deg': e['h'], 'enemy_speed_knots': e['speed'], 'remaining_hp': e['health'],
                'relation': a.get('engagementRelation'),
                'relationship_break_in_s': a.get('timeToRelationshipBreakSeconds'),
                'relationship_break_reason': a.get('relationshipBreakReason'),
                'processing_time_s': a.get('processingTime'),
                'processing_before_break': a.get('manageableBeforeRelationshipBreak'),
                'closing_km_s': a.get('closingKmPerSecond'),
            })
        snapshots.append({'t': row['t'], 'own': own, 'selected': row['combo'],
                          'mode': row['mode'], 'phase': row['phase'], 'contacts': contacts,
                          'engagement_basis': row.get('engagementBasis'),
                          'threat_response_deferred': row.get('threatResponseDeferred')})
    contacts = [e for e in case['events'] if e['kind'] == 'first_contact']
    decision_events = [e for e in case['events'] if e['kind'] == 'decision']
    previous = None
    target_changes = []
    for row in snapshots:
        target = row['selected']['target']
        if previous is not None and target != previous:
            target_changes.append({'t': row['t'], 'from': previous, 'to': target})
        previous = target
    first_dd = next(e['t'] for e in contacts if e['target'] == 'A')
    assert not any(any(e['id']=='A' for e in r['contacts']) for r in snapshots if r['t']<first_dd)
    first_kite = next((r for r in snapshots if r['selected'].get('angle',0)>90), None)
    first_unsafe = next((r for r in snapshots if (r['engagement_basis'] or {}).get('unsafeGeometryStillPresent')), None)
    first_dd_row = next(r for r in snapshots if r['t']==first_dd)
    return {
        'source': str(path.relative_to(ROOT)), 'source_sha256': hashlib.sha256(payload).hexdigest(),
        'scene': case['scene']['id'], 'synthetic': True, 'game_inputs': 0,
        'visibility_events': contacts, 'decision_events': decision_events,
        'summary': case['summary'], 'target_changes': target_changes, 'decision_snapshots': snapshots,
        'key_nodes': {
            'first_visible_bb_s':next(e['t'] for e in contacts if e['target']=='B'),
            'first_planned_kiting_relationship_s':first_kite['t'] if first_kite else None,
            'first_explicit_unsafe_geometry_s':first_unsafe['t'] if first_unsafe else None,
            'first_dd_specific_evidence_s':first_dd,
            'first_dd_snapshot':first_dd_row,
        },
        'metric_semantics': {
            'broadsideExposureSeconds':'Exposure-equivalent integral of clamp((axisAngle-45)/30,0,1) dt, not literal time above a broadside threshold.',
            'relationship_break_in_s':'Single-contact frozen-current-course diagnostic; not the time to collision or a guarantee that the chosen future maneuver fails.',
            'first_planned_kiting_relationship_s':'First saved proposal for kiting; its hidden future outcomes cannot justify unseen-contact knowledge.',
        },
        'causal_rules': [
            'Only row.enemies and contemporaneous threat assessments are used for decision snapshots.',
            'Scene initial hidden enemy positions are not evidence available before first_contact.',
            'The later 0.813 km outcome identifies failure but cannot justify a DD-specific earlier warning before DD visibility.',
        ],
    }


def main():
    path = ROOT / (sys.argv[1] if len(sys.argv)>1 else 'output/spawn-engagement-rehearsal.json')
    result = analyze(path)
    dest = ROOT/'output/failure-causal-timeline.json'
    dest.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'source':result['source'], 'first_contacts':result['visibility_events'],
                      'target_changes':result['target_changes'], 'decisions':len(result['decision_snapshots'])}, ensure_ascii=False))


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    main()
