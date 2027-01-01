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


def sectors(ship, component, mounts, registered=None):
    """An unmatched loadout retains all its unobserved turrets as threats."""
    reference=ship.get(component,{})
    bases=ship.get('A_Hull',{}).get('ANGLES',{})
    if not reference or not bases:return None
    verified={m['hardpoint']:m['base'] for m in (registered or {}).get('main',())}
    result=[]
    for name,gun in sorted(mounts, key=lambda item:int(item[0].rsplit('_',1)[1])):
        ref={**reference.get('COMMON',{}),**reference.get(name,{})}
        if (name not in bases or (bases[name] not in (0,180,-180)
                and (name not in verified or verified[name]!=bases[name]))
                or list(gun.horizSector)!=ref.get('horizSector')
                or [list(r) for r in gun.deadZone]!=ref.get('deadZone')
                or gun.numBarrels!=ref.get('numBarrels')):
            return None
        result.append(dict(base=bases[name],sector=ref['horizSector'],dead=ref['deadZone'],
                           barrels=int(gun.numBarrels),rotation=gun.rotationSpeed[0]))
    return result


def build(reference,output=ROOT/'assets/fleet/gunnery.json'):
    ref=reference.read_bytes()
    verified=json.loads((ROOT/'assets/fleet/weapons.json').read_bytes())['sector_reference']
    if hashlib.sha256(ref).hexdigest()!=verified['sha256']:
        raise ValueError('unverified sector reference')
    reference_ships={s.get('id'):s for s in json.loads(ref)['Ship']}
    raw=(ROOT/'assets/parameters'/BUILD/'GameParams.pickle').read_bytes()
    catalog=json.loads((ROOT/'output/live-expanded-ship-catalog.json').read_bytes())
    if catalog['build']!=BUILD or catalog['source_sha256']!=hashlib.sha256(raw).hexdigest():
        raise ValueError('parameter catalogue mismatch')
    out=from_parameters(decode_parameters(raw),catalog,reference_ships,verified)
    output.write_bytes((json.dumps(out,allow_nan=False,separators=(',',':'))+'\n').encode('ascii'))
    print(len(out['ships']),'ships',len(out['shells']),'shells',len(out['curves']),'curves')


def from_parameters(gp,catalog,reference_ships,verified,*,existing=None):
    fleet=weapons_catalog()
    guns,projectiles,types={},{},{}
    def add_round(item):
        if item.id in projectiles:return item.id
        fields={k:getattr(item,k,None) for k in FIELDS}
        if item.ammoType=='CS':fields['alphaPiercingCS']=item.alphaPiercingCS
        params=tuple(float(fields[key]) for key in FIELDS[:4])
        fields['curve']=types.setdefault(params,len(types))
        projectiles[item.id]=fields
        return item.id
    # Append destroyers. Curve indices and the armour solver's original
    # pressure reference must not shift as new gunboats become playable.
    for pid,fact in sorted(catalog['ships'].items(),key=lambda row:(row[1]['kind']=='Destroyer',row[0])):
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
                    ammo.append(add_round(item))
            profile=dict(sigma=component.sigmaCount,taper=component.taperDist,maxRange=component.maxDist,
                         ammo=ammo,mounts=len(b['mounts']),barrels=sum(m['barrels'] for m in b['mounts']),
                         reload=min(m['reload_s'] for m in b['mounts']),
                         **{k:getattr(mount,k) for k in DIRECTION})
            profile['arcs']=sectors(reference_ships.get(int(pid),{}),b['component'],
                [(m['hardpoint'],getattr(component,m['hardpoint'])) for m in b['mounts']],fleet.get(pid))
            if profile not in options:options.append(profile)
            switch=getattr(component,'SwitchableModeArtilleryModule',None)
            if pid in fleet and 'CS_ALT' in fleet[pid]['shells'] and switch:
                from tools.build_fixed_ammo import profile as alternative
                details=alternative(mount,component,switch)
                other,=switch.secondaryAmmoList
                round_id=add_round(gp[other])
                if round_id!=fleet[pid]['shells']['CS_ALT']['id'] or details['salvo_count']!=1:
                    raise ValueError('unbound alternate artillery')
                extra=dict(profile,ammo=[round_id],reload=details['reload_s'],
                           maxRange=details['max_range_m'],idealRadius=profile['idealRadius']*details['spread'])
                if extra not in options:options.append(extra)
        if options:guns[pid]=options
    for pid,arm in fleet.items():
        bound={a for gun in guns.get(pid,()) for a in gun['ammo']}
        if not {v['id'] for v in arm['shells'].values()}<=bound:
            raise ValueError('incomplete tactical ammunition '+pid)
    params=list(types)
    cached={}
    if existing is not None:
        for shell in existing['shells'].values():
            key=tuple(float(shell[k]) for k in FIELDS[:4])
            cached[key]=existing['curves'][shell['curve']]
    missing=[p for p in params if p not in cached]
    for start in range(0,len(missing),12):
        subset=missing[start:start+12]
        cached.update(zip(subset,curves(subset),strict=True))
    table=[cached[key] for key in params]
    out=dict(schema=1,build=catalog['build'],source_sha256=catalog['source_sha256'],sector_reference=verified,ships=guns,
             shells=projectiles,step_km=.5,curves=table)
    out['pressure_reference']=[int(pid) for pid in guns if catalog['ships'][pid]['kind']!='Destroyer']
    return out


if __name__=='__main__':
    build(Path(sys.argv[1]))
