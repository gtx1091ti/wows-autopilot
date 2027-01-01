"""Extract ship-launched depth charges and a geometry-only submarine supplement."""
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.fleet_weapons import BUILD
from wows_autopilot.gameparams import decode_parameters, plain
from wows_autopilot.ship_identity import KNIFE_SHIPS


def extract(ship, params):
    batteries = [v for k, v in ship.items() if k.endswith('_DepthChargeGuns')]
    if not batteries:
        return None
    if len(batteries) != 1:
        raise ValueError('ambiguous depth charge loadout')
    bank = batteries[0]
    mounts = [v for k, v in bank.items() if k.startswith('HP_FGB_')]
    if not mounts or any(m['typeinfo']['species'] != 'DCharge' or
                         len(m['ammoList']) != 1 or m['ammoList'] != mounts[0]['ammoList'] or
                         m['shootDist'] != mounts[0]['shootDist'] for m in mounts):
        raise ValueError('unverified depth charge assembly')
    ammo = plain(params[mounts[0]['ammoList'][0]])
    if (ammo['typeinfo']['species'] != 'DepthCharge' or ammo['withParachute']
            or not all(v > 0 for v in ammo['buoyancyToDamageCoeff'].values())
            or ammo['ignoreBuoyancyStates'] or 'Submarine' in ammo['ignoreClasses']):
        raise ValueError('not an all-depth ship battery')
    return dict(parameter=ship['id'], ammo=ammo['id'], packs=bank['maxPacks'],
                reload=bank['reloadTime'], pulses=bank['numShots'], spacing=bank['shotDelay'],
                mounts=len(mounts), throw_native=mounts[0]['shootDist'],
                fuse=ammo['timer'], fuse_error=ammo['timerDeltaAbsolute'],
                splash_native=ammo['depthSplashRadius'])


def main():
    out = ROOT / 'assets/fleet'
    motion = json.loads((out/'motion.json').read_bytes())
    raw = (ROOT / 'assets/parameters' / BUILD / 'GameParams.pickle').read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if motion['build'] != BUILD or motion['source_sha256'] != digest:
        raise ValueError('unverified game parameter source')
    params = decode_parameters(raw)
    entries = {}
    for pid in sorted(KNIFE_SHIPS):
        name = motion['ships'][str(pid)]['parameter_name']
        ship = plain(params[name])
        if ship['id'] != pid:
            raise ValueError('depth charge ship mismatch')
        battery = extract(ship, params)
        if battery:
            entries[str(pid)] = battery
    result = dict(schema=1, build=BUILD, source_sha256=digest, ships=entries)
    (out/'knife-depth.json').write_bytes((json.dumps(result, indent=2)+'\n').encode())
    # Hull geometry for collision checks, not a fleet-motion entry or a duty role.
    supplement=submarine_hulls(params,BUILD,digest)
    (out/'submarine-hulls.json').write_bytes((json.dumps(supplement,sort_keys=True,indent=2)+'\n').encode())


def submarine_hulls(params,build,digest):
    sizes = {}
    for record in params.values():
        kind = getattr(record, 'typeinfo', None)
        if getattr(kind, 'type', None) != 'Ship' or getattr(kind, 'species', None) != 'Submarine':
            continue
        hulls = [tuple(h.size[:2]) for name,h in vars(record).items()
                 if name.endswith('_Hull') and hasattr(h,'size')]
        if (not hulls or not all(length > beam > 0 for length,beam in hulls)
                or str(record.id) in sizes):
            raise ValueError('unverified submarine dimensions')
        sizes[str(record.id)] = sorted(set(hulls))
    return dict(schema=1, build=build, source_sha256=digest, hulls_m=sizes)


if __name__ == '__main__':
    main()
