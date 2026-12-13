"""Export checked horizontal secondary mounts; never a damage calibration."""
import hashlib
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.firing_arcs import compile_envelope, coverage, FiringEnvelope


def export():
    local = ROOT / 'assets/parameters/13699633/PGSB210_Schlieffen.json'
    reference_path = ROOT / 'output/shiptool-schlieffen-reference.json'
    bundle = json.loads(local.read_text(encoding='utf-8'))
    reference_file = json.loads(reference_path.read_text(encoding='utf-8'))
    reference = next(s for s in reference_file['ships'] if s['id'] == bundle['parameter_id'])
    # Reuse the existing independent identity/sector/dead-zone cross-check.
    envelope = FiringEnvelope(compile_envelope(bundle, reference))
    ship = bundle['raw_ship']
    orientation = reference['A_Hull']['ANGLES']
    mounts = []
    boundaries = {0.0}
    for name, raw in ship['A_ATBA'].items():
        if not name.startswith('HP_') or not isinstance(raw, dict) or not raw.get('ammoList'):
            continue
        base = orientation[name]
        ammo_name = raw['ammoList'][0]
        ammo = bundle['ammunition'][ammo_name]
        nominal = raw['numBarrels'] * ammo['alphaDamage'] / raw['shotDelay']
        if not all(math.isfinite(v) for v in (base, nominal)) or nominal <= 0:
            raise ValueError('invalid physical mount ' + name)
        mounts.append({
            'id': name, 'baseDegrees': base, 'sectorDegrees': raw['horizSector'],
            'deadZonesDegrees': raw['deadZone'], 'barrels': raw['numBarrels'],
            'reloadSeconds': raw['shotDelay'], 'ammoName': ammo_name,
            'ammoAlpha': ammo['alphaDamage'], 'nominalAlphaPerSecond': nominal,
        })
        for endpoint in raw['horizSector']:
            boundaries.add((base + endpoint) % 360)
        for zone in raw['deadZone']:
            for endpoint in zone:
                boundaries.add((base + endpoint) % 360)
    mounts.sort(key=lambda m: int(m['id'].rsplit('_', 1)[1]))
    # Every interval of constant angular membership has one midpoint; endpoints
    # are included separately because source sectors use inclusive boundaries.
    edges = sorted(boundaries)
    probes = edges + [((a + (edges[(i + 1) % len(edges)] - a) % 360 / 2) % 360)
                     for i, a in enumerate(edges)]
    at = lambda a: coverage(ship, bundle['ammunition'], orientation, a, 'A_ATBA')
    peak = max(at(a)['nominal_alpha_per_second'] for a in probes)
    for mount in mounts:
        mount['weight'] = mount['nominalAlphaPerSecond'] / peak
    angles = (0, 15, 38, 57, 90, 140, 160, 180, -15, -38, -90, -140)
    samples = []
    for angle in angles:
        c = at(angle)
        samples.append({'relativeDegrees': angle, 'mountIds': c['mounts'],
                        'fraction': c['nominal_alpha_per_second'] / peak,
                        'legacyConservativeLutFraction': envelope.at(angle)['secondary']})
    data = {
        'schema': 1, 'build': str(bundle['build']), 'parameterId': bundle['parameter_id'],
        'shipName': bundle['parameter_name'], 'live_verified': False,
        'fullSideReference': peak,
        'referenceMeaning': 'Maximum static nominal alpha per second deliverable to a single horizontal bearing, not effective HP damage.',
        'totalPhysicalNominalAlphaPerSecond': sum(m['nominalAlphaPerSecond'] for m in mounts),
        'totalPhysicalFraction': sum(m['weight'] for m in mounts),
        'sourceHashes': {
            str(local.relative_to(ROOT)).replace('\\', '/'): hashlib.sha256(local.read_bytes()).hexdigest(),
            str(reference_path.relative_to(ROOT)).replace('\\', '/'): hashlib.sha256(reference_path.read_bytes()).hexdigest(),
        },
        'orientationSource': reference_file['source'],
        'sectorCrosscheck': 'local and reference horizSector/deadZone match on each mounted battery',
        'angularEvaluation': 'Exact source sector membership; optional symmetric bearing uncertainty is evaluated by the JS allocator.',
        'mounts': mounts, 'samples': samples,
        'limitations': [
            'Horizontal far-field geometry only; no elevation, parallax or terrain clearance.',
            'Nominal alpha/reload weights do not establish effective accuracy, penetration or damage.',
            'No live per-secondary-mount reload, traverse, damage-state or hardpoint binding validation.',
            'Source inclusive endpoints can be fragile at exact boundary angles; a caller may request symmetric angular uncertainty.',
            'The older LUT takes a fixed positive angular neighbor and is not mirror-symmetric at some boundaries; exact values are reported separately.',
        ],
    }
    out = ROOT / 'output/schlieffen-secondary-mounts.json'
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    return data


if __name__ == '__main__':
    data = export()
    print(json.dumps({'mounts': len(data['mounts']), 'fullSideReference': data['fullSideReference'],
                      'totalPhysicalFraction': data['totalPhysicalFraction'], 'live_verified': False}))
