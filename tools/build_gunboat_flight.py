"""Earliest nominal main-shell arrivals for open-water manoeuvre forecasts.

Every visible contact has its own physical guns. A lower envelope includes
every indexed projectile and module option, not an assumed selected shell.
An emitted shot and its reconstructed arrival always take precedence.
"""
from pathlib import Path
import json
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.build_gunnery_profiles import curves
from wows_autopilot.fleet_weapons import BUILD


def build(path):
    src=json.loads((ROOT/'assets/fleet/fire-profiles.json').read_bytes())
    fleet=json.loads((ROOT/'assets/fleet/weapons.json').read_bytes())
    if (src['schema']!=1 or src['build']!=BUILD or src['source_sha256']!=fleet['source_sha256']
            or src['reference_sha256']!=fleet['sector_reference']['sha256']):
        raise ValueError('mismatched projectile data')
    document=from_profiles(src)
    path.write_bytes((json.dumps(document,separators=(',',':'),allow_nan=False)+'\n').encode('ascii'))
    print(len(document['ships']),'ships',len(document['curves']),'earliest arrival windows')


def _groups(src):
    groups={}
    for pid,ship in src['ships'].items():
        groups[pid]=sorted({str(i) for g in ship['groups'] if g['role']=='main'
                            for m in g['mounts'] for i in m['ammo']})
    rows={key:tuple(projectile[k] for k in ('speed','mass','caliber','drag'))
          for key,projectile in src['shells'].items()}
    return {pid:tuple(sorted(set(rows[k] for k in guns))) for pid,guns in groups.items() if guns}


def from_profiles(src,*,reference=None,profiles=None):
    groups=_groups(src)
    known={}
    if reference is not None and profiles is not None:
        if reference['source_sha256']!=profiles['source_sha256']:
            raise ValueError('mismatched flight profiles')
        for pid,key in _groups(reference).items():
            if pid in profiles['ships']:
                known[key]=tuple(profiles['curves'][profiles['ships'][pid][0]])
    keys=sorted({row for params in set(groups.values())-known.keys() for row in params})
    times={}
    for i in range(0,len(keys),12):
        chunk=keys[i:i+12]
        for key,profile in zip(chunk,curves(chunk),strict=True):
            times[key]=profile['seconds']
    seen,records,table={}, {}, []
    for pid,params in sorted(groups.items()):
        if params in known:
            combined=known[params]
        else:
            combined=tuple(min(col) for col in zip(*(times[k] for k in params)))
        if not combined or any(a>=b for a,b in zip(combined,combined[1:])):
            raise ValueError('invalid flight table for '+pid)
        if combined not in seen:
            seen[combined]=len(table)
            table.append(combined)
        records[pid]=[seen[combined],max(k[0] for k in params)]
    return dict(schema=1,build=src['build'],source_sha256=src['source_sha256'],
                step_km=.5,ships=records,curves=table)


if __name__=='__main__':
    build(ROOT/'assets/fleet/gunboat-flight.json')
