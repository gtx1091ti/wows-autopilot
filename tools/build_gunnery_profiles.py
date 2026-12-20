"""Compile versioned WoWS gunnery inputs. Offline only; do not read game files during play."""
import hashlib
import json
from pathlib import Path
import sys

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.gameparams import decode_parameters
from wows_autopilot.fleet_weapons import BUILD, weapons_catalog
from tools.fit_shell_arcs import fly

RANGES=np.arange(.5,26.01,.5)
DIRECTION=('idealDistance','idealRadius','minRadius','delim','radiusOnZero','radiusOnDelim','radiusOnMax')
FIELDS=('bulletSpeed','bulletMass','bulletDiametr','bulletAirDrag','bulletKrupp','bulletCapNormalizeMaxAngle',
        'bulletRicochetAt','bulletAlwaysRicochetAt','alphaPiercingHE','alphaDamage','bulletDetonatorThreshold',
        'bulletDetonator','ammoType')


def curves(params):
    # Group identical shell types. A dense low-elevation grid is inverted
    # once outside the simulation. No aiming tables are fitted to test hits.
    args=np.asarray(params,dtype=float).T
    angles=np.arange(-4.,26.01,.05)
    batch=np.tile(angles,len(params))
    v,m,c,cd=(np.repeat(q,len(angles)) for q in args)
    results=fly(batch,18.,9.8,1.,v,m,c,cd,dt=.025,impact=True)
    matrices=[r.reshape(len(params),-1) for r in results]
    for i in range(len(params)):
        d,sec,speed,fall=(r[i] for r in matrices)
        end=int(np.nanargmax(d))+1
        kd=d[:end]/1000
        if kd[0]>RANGES[0] or not np.all(np.diff(kd)>0):
            raise ValueError('non-monotonic game curve')
        x=RANGES[RANGES<=kd[-1]]
        def sample(values,precision):
            return np.round(np.interp(x,kd,values[:end]),precision).tolist()
        yield dict(seconds=sample(sec/2.75,3),velocity=sample(speed,1),fall=sample(fall,3))


def sectors(ship, component, mounts):
    """An unmatched loadout retains all its unobserved turrets as threats."""
    reference=ship.get(component,{})
    bases=ship.get('A_Hull',{}).get('ANGLES',{})
    if not reference or not bases:return None
    result=[]
    for name,gun in sorted(mounts, key=lambda item:int(item[0].rsplit('_',1)[1])):
        ref={**reference.get('COMMON',{}),**reference.get(name,{})}
        if (name not in bases or bases[name] not in (0,180,-180)
                or list(gun.horizSector)!=ref.get('horizSector')
                or [list(r) for r in gun.deadZone]!=ref.get('deadZone')
                or gun.numBarrels!=ref.get('numBarrels')):
            return None
        result.append(dict(base=bases[name],sector=ref['horizSector'],dead=ref['deadZone'],
                           barrels=int(gun.numBarrels),rotation=gun.rotationSpeed[0]))
    return result


def build(reference):
    ref=reference.read_bytes()
    verified=json.loads((ROOT/'assets/fleet/weapons.json').read_bytes())['sector_reference']
    if hashlib.sha256(ref).hexdigest()!=verified['sha256']:
        raise ValueError('unverified sector reference')
    reference_ships={s.get('id'):s for s in json.loads(ref)['Ship']}
    raw=(ROOT/'assets/parameters'/BUILD/'GameParams.pickle').read_bytes()
    catalog=json.loads((ROOT/'output/live-expanded-ship-catalog.json').read_bytes())
    if catalog['build']!=BUILD or catalog['source_sha256']!=hashlib.sha256(raw).hexdigest():
        raise ValueError('parameter catalogue mismatch')
    gp=decode_parameters(raw)
    fleet=weapons_catalog()
    guns,projectiles,types={},{},{}
    for pid,fact in sorted(catalog['ships'].items()):
        if fact['kind']!='Battleship' and pid not in fleet:
            continue
        ship=gp[fact['name']]
        options=[]
        for b in fact['batteries']['artillery']:
            if not b['mounts']:continue
            component=getattr(ship,b['component'])
            mount=getattr(component,b['mounts'][0]['hardpoint'])
            ammo=[]
            for gun in b['mounts']:
                for a in gun['ammo']:
                    item=gp[a['name']]
                    if item.id in ammo:continue
                    ammo.append(item.id)
                    if item.id not in projectiles:
                        fields={k:getattr(item,k,None) for k in FIELDS}
                        params=tuple(float(fields[key]) for key in FIELDS[:4])
                        fields['curve']=types.setdefault(params,len(types))
                        projectiles[item.id]=fields
            profile=dict(sigma=component.sigmaCount,taper=component.taperDist,maxRange=component.maxDist,
                         ammo=ammo,mounts=len(b['mounts']),barrels=sum(m['barrels'] for m in b['mounts']),
                         reload=min(m['reload_s'] for m in b['mounts']),
                         **{k:getattr(mount,k) for k in DIRECTION})
            profile['arcs']=sectors(reference_ships.get(int(pid),{}),b['component'],
                [(m['hardpoint'],getattr(component,m['hardpoint'])) for m in b['mounts']])
            if profile not in options:options.append(profile)
        if options:guns[pid]=options
    params=list(types)
    table=[c for start in range(0,len(params),12) for c in curves(params[start:start+12])]
    out=dict(schema=1,build=BUILD,source_sha256=catalog['source_sha256'],sector_reference=verified,ships=guns,
             shells=projectiles,step_km=.5,curves=table)
    (ROOT/'assets/fleet/gunnery.json').write_text(json.dumps(out,allow_nan=False,separators=(',',':'))+'\n',encoding='ascii')
    print(len(guns),'ships',len(projectiles),'shells',len(table),'curves')


if __name__=='__main__':
    build(Path(sys.argv[1]))
