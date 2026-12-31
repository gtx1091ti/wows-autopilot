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
    groups={}
    for pid,ship in src['ships'].items():
        groups[pid]=sorted({str(i) for g in ship['groups'] if g['role']=='main'
                            for m in g['mounts'] for i in m['ammo']})
    rows={key:tuple(projectile[k] for k in ('speed','mass','caliber','drag'))
          for key,projectile in src['shells'].items()}
    keys=sorted({rows[k] for guns in groups.values() for k in guns})
    times={}
    for i in range(0,len(keys),12):
        chunk=keys[i:i+12]
        for key,profile in zip(chunk,curves(chunk),strict=True):
            times[key]=profile['seconds']
    seen,records,table={}, {}, []
    for pid,ids in sorted(groups.items()):
        if not ids:continue
        alternatives=[times[rows[ammo]] for ammo in ids]
        combined=tuple(min(col) for col in zip(*alternatives))
        if not combined or any(a>=b for a,b in zip(combined,combined[1:])):
            raise ValueError('invalid flight table for '+pid)
        if combined not in seen:
            seen[combined]=len(table)
            table.append(combined)
        records[pid]=[seen[combined],max(rows[ammo][0] for ammo in ids)]
    document=dict(schema=1,build=BUILD,source_sha256=src['source_sha256'],
                  step_km=.5,ships=records,curves=table)
    path.write_bytes((json.dumps(document,separators=(',',':'),allow_nan=False)+'\n').encode('ascii'))
    print(len(records),'ships',len(keys),'trajectories',len(table),'earliest arrival windows')


if __name__=='__main__':
    build(ROOT/'assets/fleet/gunboat-flight.json')
