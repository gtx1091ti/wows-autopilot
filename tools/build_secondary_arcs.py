"""Build secondary shell trajectories from the active fleet and its bound client data."""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.build_incoming_arcs import BUILD, FRACTIONS, HEIGHT_M, RANGES, calculate
from wows_autopilot.gameparams import decode_parameters


def build():
    fleet = json.loads((ROOT / 'assets/fleet/weapons.json').read_bytes())
    binary = (ROOT / 'assets/parameters' / BUILD / 'GameParams.pickle').read_bytes()
    if fleet['build'] != BUILD or hashlib.sha256(binary).hexdigest() != fleet['source_sha256']:
        raise ValueError('secondary mounts and projectile data must use the same client')
    parameters = decode_parameters(binary)
    shells = {}
    for ship in fleet['ships'].values():
        assemblies=[ship['secondary'],*(h['secondary'] for h in ship.get('hulls',{}).values() if 'secondary' in h)]
        for mount in (m for group in assemblies for m in group['mounts']):
            name = mount['ammoName']
            shell = parameters[name]
            if shell.name != name or shell.alphaDamage != mount['ammoAlpha']:
                raise ValueError('unmatched secondary projectile ' + name)
            shells[name] = {'id': shell.id, 'params': [getattr(shell, k) for k in
                ('bulletSpeed', 'bulletMass', 'bulletDiametr', 'bulletAirDrag')]}
    curves = calculate([s['params'] for s in shells.values()])
    for record, trajectory in zip(shells.values(), curves, strict=True):
        record.update(trajectory)
    return {'schema': 1, 'build': BUILD, 'source_sha256': fleet['source_sha256'],
            'ranges_km': RANGES.tolist(), 'height_m': HEIGHT_M,
            'fractions': len(FRACTIONS), 'curves': shells}


if __name__ == '__main__':
    catalogue = build()
    path = ROOT / 'assets/fleet/secondary-arcs.json'
    path.write_bytes(json.dumps(catalogue, allow_nan=False, separators=(',', ':')).encode('ascii'))
    print(path, len(catalogue['curves']), 'curves')
