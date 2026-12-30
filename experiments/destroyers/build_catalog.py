"""Snapshot audited numerical inputs for the offline destroyer lab, never the port."""
import argparse
import base64
import zlib
import struct
import hashlib
import json
import math
from pathlib import Path

from tools.build_fleet_weapons import mounts
from wows_autopilot.gameparams import decode_parameters, plain

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
# Historical Marceau observations remain available for offline comparisons.
# Live eligibility is defined independently by ship_identity and roles.json.
ROLES = {4179507024: 'knife_destroyer', 3445503824: 'knife_destroyer',
         3435018064: 'knife_destroyer', 4074649424: 'knife_destroyer',
         4074649296: 'he_gun_destroyer'}


def checked_bytes(path, sha256):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != sha256:
        raise ValueError(f'catalogue and {path.name} describe different inputs')
    return raw


def battery(ship, rs, gp, kind):
    rows = mounts(ship, rs, kind)
    if not rows or len({tuple(r['ammo']) for r in rows}) != 1:
        raise ValueError(f'missing or mixed {kind}')
    for m in rows:
        name = m['hardpoint']
        m['reference_xy'] = rs['A_Hull']['POSITIONS'][name][:2]
        if len(m['reference_xy']) != 2 or max(map(abs, m['reference_xy'])) > 1:
            raise ValueError(f'invalid mount position {name}')
        if not (m['rotation'] > 0 and m['reload'] > 0 and m['barrels'] > 0):
            raise ValueError(f'invalid mount data {name}')
        m['hud_xy'] = m.pop('position')  # Join UI rows only. Never use this as a world offset.
        if kind.endswith('_Torpedoes'):
            m['fan_values_deg'] = ship[kind][name]['torpedoAngles']
            m['interval_s'] = ship[kind][name]['timeBetweenShots']
            if m['barrels'] > 1 and not m['interval_s'] > 0:
                raise ValueError('missing release interval')
    return rows


def effects(gp, motion):
    # Keep learned (always applied) modifiers separate from transient conditions.
    crews = [plain(gp[k])['Skills']['TriggerSpeed'] for k in
             ('PCW001_CrewCommon', 'PFW001_DefaultCrew', 'PJW001_DefaultCrew')]
    speed = crews[0]
    trigger = speed['LogicTrigger']
    if (any(c != speed for c in crews[1:]) or speed['skillType'] != 65 or
            trigger['triggerType'] != 'entityIsInvisibleTrigger' or
            trigger['coolingDelay'] != 0 or trigger['duration'] != 0 or
            set(trigger['modifiers']) != {'speedCoef'} or set(speed['modifiers']) != {'GMShotDelay'}):
        raise ValueError('unexpected destroyer commander skill')
    keys = {'GMRotationSpeed', 'GMShotDelay', 'GTRotationSpeed', 'GTShotDelay',
            'GMMaxDist', 'torpedoSpeedMultiplier', 'torpedoRangeCoefficient'}
    upgrades = {}
    for name, binding in sorted(motion['equipment'].items()):
        row = plain(gp[name])
        if row['id'] != binding['id']:
            raise ValueError('equipment identity mismatch')
        factors = {}
        for key, x in row.get('modifiers', {}).items():
            if key in keys:
                v = x.get('Destroyer', 1.) if isinstance(x, dict) else x
                if not math.isfinite(v) or v <= 0:
                    raise ValueError('invalid equipment modifier')
                if v != 1.:
                    factors[key] = v
        if factors:
            upgrades[name] = factors
    return {'TriggerSpeed': dict(id=speed['skillType'], learned=speed['modifiers'],
                                 condition=trigger['triggerType'], active=trigger['modifiers']),
            'TorpedoSpeed': plain(gp['PFW001_DefaultCrew'])['Skills']['TorpedoSpeed']['modifiers']['torpedoSpeedMultiplier'],
            'TorpedoReload': plain(gp['PFW001_DefaultCrew'])['Skills']['TorpedoReload']['modifiers']['GTShotDelay'],
            'equipment': upgrades}


def waterlines(path, motion):
    """Retain only inner rectangle and outer radius measurements for the audit."""
    data = json.loads(path.read_bytes())
    if (data['schema'] != 1 or data['build'] != motion['build'] or data['station_m'] != 3
            or data['level_m'] != 1 or data['source_sha256'] != motion['source_sha256']):
        raise ValueError('wrong section build')
    result = {}
    for pid in ('4181669328', '4076812240', '4181636912', '3760109296', '4284429648',
                '4179507024', '3445503824', '3435018064', '4074649424', '4074714928', '3539908432', '4282267344'):
        source = data['sections'][data['ships'][pid]]
        rows, columns = source['rows'], source['cols']
        if not 3 <= rows <= 513 or not 1 <= columns <= 256 or not rows % 2:
            raise ValueError('invalid section dimensions')
        decoder = zlib.decompressobj()
        raw = decoder.decompress(base64.b64decode(source['data'], validate=True), 2 * rows * columns + 1)
        if (not decoder.eof or decoder.unused_data or len(raw) != 2 * rows * columns
                or hashlib.sha256(raw).hexdigest() != source['sha256']):
            raise ValueError('invalid section payload')
        widths = [struct.unpack_from('<H', raw, i * 2 * columns)[0] / 10 for i in range(rows)]
        # The shell grid is dilated by one station. Back away one station
        # longitudinally, plus a metre transversely. No underwater claim.
        centre = rows // 2
        options = []
        for i in range(2, centre + 1):
            beam = min(widths[centre - i:centre + i + 1]) - 1.
            if beam <= 0:
                break
            length = (i - 1) * data['station_m']
            options.append((length * beam, length, beam))
        _, length, beam = max(options)
        radius = max(math.hypot((abs(i - centre) + 1) * data['station_m'], w)
                     for i, w in enumerate(widths) if w > 0)
        # A second, narrower inner rectangle for the transverse-crossing
        # proof. Require >=4 metres half-width before the same one metre
        # erosion and one-station longitudinal trim. No bow-tip extrapolation.
        lo, hi = centre, centre
        while lo > 0 and widths[lo-1] >= 4.:
            lo -= 1
        while hi + 1 < rows and widths[hi+1] >= 4.:
            hi += 1
        if centre-lo < 2 or hi-centre < 2 or widths[centre] < 4.:
            raise ValueError('no continuous interior segment at the waterline')
        aft = (centre - lo - 1) * data['station_m']
        fore = (hi - centre - 1) * data['station_m']
        spine_beam = min(widths[lo:hi+1]) - 1.
        result[pid] = dict(name=motion['ships'][pid]['parameter_name'],
                           fore_m=fore, aft_m=aft, spine_beam_m=round(spine_beam, 3),
                           half_length_m=length, half_beam_m=round(beam, 3),
                           outer_m=math.ceil(radius), section_sha256=source['sha256'])
    return result


def build(parameters, reference, sections):
    fleet = ROOT / 'assets' / 'fleet'
    motion = json.loads((fleet / 'motion.json').read_bytes())
    weapons = json.loads((fleet / 'weapons.json').read_bytes())
    if (motion['build'], motion['source_sha256']) != (weapons['build'], weapons['source_sha256']):
        raise ValueError('inconsistent fleet build')
    sector = weapons['sector_reference']
    ref = json.loads(checked_bytes(reference, sector['sha256']))
    if ref['VERSION'] != sector['version']:
        raise ValueError('wrong sector version')
    gp = decode_parameters(checked_bytes(parameters, motion['source_sha256']))
    data = dict(schema=1, offline_only=True, build=motion['build'],
                source_sha256=motion['source_sha256'], sector_reference=sector, effects=effects(gp, motion),
                waterlines=waterlines(sections, motion), ships={})
    for ship_id, role in ROLES.items():
        rs, = (s for s in ref['Ship'] if s['id'] == ship_id)
        ship = plain(gp[rs['name']])
        stat = motion['ships'][str(ship_id)]
        if (ship['id'], stat['parameter_name'], stat['kind']) != (ship_id, rs['name'], 'Destroyer'):
            raise ValueError('wrong identity')
        main, = [k for k in rs if k.endswith('_Artillery')]
        guns = battery(ship, rs, gp, main)
        he, = [gp[k] for k in guns[0]['ammo'] if gp[k].ammoType == 'HE']
        other, = (p for p in ref['Projectile'] if p['name'] == he.name)
        for key in ('bulletSpeed', 'bulletMass', 'bulletAirDrag', 'bulletDiametr'):
            if not math.isclose(getattr(he, key), other[key], abs_tol=1e-6):
                raise ValueError(f'inconsistent projectile {key}')
        distance = ship[main]['maxDist'] / 1000
        if not math.isclose(rs[main]['maxDist'] / 1000, distance):
            raise ValueError('main range mismatch')
        # Rounded reference times, no claim of a fitted short range trajectory.
        times = list(other['TRAJECTORY']['flightTime'])
        while times and times[-1] is None:
            times.pop()
        if (len(times) < 1 + math.ceil(distance) or times[0] is not None
                or not all(b > a for a, b in zip([0] + times[1:], times[1:]))):
            raise ValueError('missing/sparse HE trajectory')
        tubes = {}
        for component in sorted(k for k in rs if k.endswith('_Torpedoes')):
            launchers = battery(ship, rs, gp, component)
            key, = launchers[0]['ammo']
            t = gp[key]
            if t.ammoType != 'torpedo' or min(t.speed, t.maxDist, t.armingTime) <= 0:
                raise ValueError('invalid torpedo')
            tubes[component] = dict(mounts=launchers, ammo_id=t.id, speed_kn=t.speed,
                                    arming_s=t.armingTime, range_km=round(t.maxDist * .03, 4))
        if role == 'knife_destroyer' and not tubes:
            raise ValueError('assault role without torpedo armament')
        data['ships'][str(ship_id)] = dict(name=rs['name'], role=role,
            main=dict(mounts=guns, he_id=he.id, range_km=distance, he_time_s=times),
            torpedoes=tubes)
    return data


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--parameters', required=True, type=Path)
    parser.add_argument('--reference', required=True, type=Path)
    parser.add_argument('--sections', required=True, type=Path)
    parser.add_argument('--out', default=HERE / 'catalog.json', type=Path)
    args = parser.parse_args()
    result = build(args.parameters, args.reference, args.sections)
    args.out.write_bytes((json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode())
    print(len(result['ships']), 'offline profiles', hashlib.sha256(args.out.read_bytes()).hexdigest())
