"""Compile a numeric map of impact IDs and projectile types, without loading GameParams in battle."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.gameparams import decode_parameters
from wows_autopilot.artillery_packets import BUILD


def compile_index():
    path = ROOT/'assets/parameters'/BUILD/'GameParams.pickle'
    data = path.read_bytes()
    source = hashlib.sha256(data).hexdigest()
    guns = json.loads((ROOT/'assets/fleet/fire-profiles.json').read_bytes())
    if guns['build'] != BUILD or source != guns['source_sha256']:
        raise ValueError('impact and gun parameters must use the same source')
    return from_parameters(decode_parameters(data),guns)


def from_parameters(params,guns):
    table, artillery = {}, {}
    for v in params.values():
        identity = getattr(v, 'typeinfo', None)
        if getattr(identity, 'type', None) != 'Projectile' or not getattr(v, 'ammoType', None):
            continue
        key = str(v.id)
        species = str(identity.species)
        ammo = str(v.ammoType)
        if key in guns['shells'] and guns['shells'][key]['type'] != ammo:
            raise ValueError('ambiguous projectile type')
        if table.setdefault(key, [species, ammo]) != [species, ammo]:
            raise ValueError('ambiguous projectile identity')
        if species=='Artillery' and key in guns['shells']:
            artillery[key] = dict(type=ammo,alpha=v.alphaDamage,caliber=v.bulletDiametr,
                                  ricochet=v.bulletRicochetAt,guaranteed=v.bulletAlwaysRicochetAt)
    if not guns['shells'].keys() <= table.keys():
        raise ValueError('gun catalog not covered')
    return dict(schema=1, build=guns['build'], source_sha256=guns['source_sha256'], projectiles=table, artillery=artillery)


if __name__ == '__main__':
    doc = compile_index()
    target = ROOT/'assets/fleet/impact-index.json'
    target.write_bytes((json.dumps(doc, sort_keys=True, separators=(',', ':'))+'\n').encode('utf8'))
    print(len(doc['projectiles']), 'projectiles', target.stat().st_size, 'bytes')
