"""Compile the current client's numerical gun and shell profiles for observation.

The live reader never opens the parameter archive. The existing ship data
snapshot is used solely to disambiguate turret zero angles at build time.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.gameparams import decode_parameters
from wows_autopilot.fleet_weapons import BUILD
from wows_autopilot.ship_motion_inputs import hull_envelope
from tools.build_gunnery_profiles import sectors


def positive(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError('invalid numerical gun parameter')
    return value


def compile_profiles(reference):
    pinned = json.loads((ROOT/'assets/fleet/weapons.json').read_bytes())['sector_reference']['sha256']
    ref = Path(reference).read_bytes()
    if hashlib.sha256(ref).hexdigest() != pinned:
        raise ValueError('mount angle reference changed')
    layouts = {r['id']: r for r in json.loads(ref)['Ship'] if r.get('id')}
    src = (ROOT/'assets/parameters'/BUILD/'GameParams.pickle').read_bytes()
    digest = hashlib.sha256(src).hexdigest()
    facts = json.loads((ROOT/'output/live-expanded-ship-catalog.json').read_bytes())
    if facts['build'] != BUILD or digest != facts['source_sha256']:
        raise ValueError('catalog does not describe this build')
    params = decode_parameters(src)
    return from_parameters(params,facts,layouts,pinned)


def from_parameters(params,facts,layouts,pinned):
    shells, ships = {}, {}

    def ammunition(mount):
        ids = set()
        for item in mount['ammo']:
            shell = params[item['name']]
            spec = dict(speed=positive(shell.bulletSpeed), mass=positive(shell.bulletMass),
                        caliber=positive(shell.bulletDiametr), drag=positive(shell.bulletAirDrag),
                        type=shell.ammoType)
            key = int(shell.id)
            if shells.setdefault(key, spec) != spec:
                raise ValueError('ammunition ID collision')
            ids.add(key)
        return sorted(ids)

    for pid, fact in sorted(facts['ships'].items()):
        ship = params[fact['name']]
        if ship.id != int(pid):
            raise ValueError('catalog identity changed')
        groups = []
        for role in ('artillery', 'atba'):
            for battery in fact['batteries'][role]:
                mounts = sorted(battery['mounts'], key=lambda m: int(m['hardpoint'].rsplit('_', 1)[1]))
                if not mounts:
                    continue
                guns = getattr(ship, battery['component'])
                raw = [(m['hardpoint'], getattr(guns, m['hardpoint'])) for m in mounts]
                # An installation with a nonconsecutive index may still
                # identify ammunition, but must not fabricate a turret ID.
                numbered = [int(name.rsplit('_', 1)[1]) for name, _ in raw]
                direct = role == 'artillery' and numbered == list(range(1, len(raw)+1))
                arcs = sectors(layouts.get(int(pid), {}), battery['component'], raw) if direct else None
                rows = []
                for i, m in enumerate(mounts):
                    ids = ammunition(m)
                    rate = m.get('rotation_speed_raw')
                    entry = dict(ammo=ids, barrels=int(positive(m['barrels'])),
                                 reload=positive(m['reload_s']))
                    if direct:
                        if rate and rate[0] and rate[0] > 0:
                            entry['rotation'] = positive(rate[0])
                        if arcs:
                            entry['base'] = arcs[i]['base']
                            entry['sector'] = arcs[i]['sector']
                    if direct or entry not in rows:
                        rows.append(entry)
                group = dict(role='main' if role == 'artillery' else 'secondary',
                             indexed=direct, mounts=rows)
                if group not in groups:
                    groups.append(group)
        # The detailed catalog can override a ship without carrying its
        # hull list. Bind this geometry once from the matching build.
        sizes=[]
        for v in fact['hull_variants']:
            deck=v.get('deck_height_m')
            model=getattr(ship,v['component'])
            if not deck or not getattr(model,'size',None):
                continue
            dims=hull_envelope({'size':model.size},.03)
            sizes.append((dims['halfLengthKm']*1000,dims['halfBeamKm']*1000,2*positive(deck)))
        hull=[round(max(col),4) for col in zip(*sizes)] if sizes else None
        ships[pid] = dict(kind=fact['kind'], groups=groups,hull_m=hull)
    return dict(schema=1, build=facts['build'], source_sha256=facts['source_sha256'], reference_sha256=pinned,
                ships=ships, shells=shells)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reference', type=Path)
    parser.add_argument('--out', type=Path, default=ROOT/'assets/fleet/fire-profiles.json')
    args = parser.parse_args()
    data = compile_profiles(args.reference)
    args.out.write_bytes((json.dumps(data, sort_keys=True, ensure_ascii=True, allow_nan=False,
                                    separators=(',', ':'))+'\n').encode('ascii'))
    print(len(data['ships']), 'ships', len(data['shells']), 'projectiles', args.out.stat().st_size, 'bytes')


if __name__ == '__main__':
    main()
