"""Offline binding of main HE and SAP projectiles, including alternative mounts.

Use this client's values for the shells and guns. The independent impact
angle reference must match the reference already pinned by the fleet.
No entry grants a ship or a projectile a duty permission.
"""
import argparse
import hashlib
import json
from math import isclose, isfinite
from pathlib import Path
from statistics import median
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.gameparams import decode_parameters, plain
from wows_autopilot.fleet_weapons import BUILD
from tools.build_fleet_weapons import table

PHYSICS = ('bulletSpeed','bulletMass','bulletDiametr','bulletAirDrag')
DISPERSION = ('idealDistance','idealRadius','minRadius','delim',
              'radiusOnZero','radiusOnDelim','radiusOnMax')
# Direct-fire visibility for the four development batteries. This list
# limits generated terrain files only. It is not used to choose aim points.
ARC_BATTERIES = (3550361328,4074649424,4179506640,3864933840)


def save(path, data):
    path.parent.mkdir(exist_ok=True,parents=True)
    path.write_bytes((json.dumps(data,ensure_ascii=True,sort_keys=True,
                      allow_nan=False,separators=(',',':'))+'\n').encode('ascii'))


def projectile(shell, reference):
    ammo = shell.ammoType
    field = 'alphaPiercingHE' if ammo=='HE' else 'alphaPiercingCS'
    penetration=getattr(shell,field)
    if penetration<=0 or shell.bulletDiametr<=0 or shell.alphaDamage<=0:
        raise ValueError('invalid_shell')
    if not reference or not (reference.get('TRAJECTORY')or{}).get('impactAngle'):
        raise ValueError('no_verified_fall')
    for key in (*PHYSICS,field,'bulletRicochetAt','bulletAlwaysRicochetAt'):
        if not isclose(reference[key],getattr(shell,key),abs_tol=.000001):
            raise ValueError('projectile_reference_mismatch')
    angles=reference['TRAJECTORY']['impactAngle'][1:]
    if len(angles)<2 or any(type(v)not in (int,float) or not 0<=v<=90 for v in angles):
        raise ValueError('invalid_fall')
    out={k:getattr(shell,k)for k in (*PHYSICS,'id','name','ammoType','alphaDamage')}
    out.update(penetration_mm=penetration,fall_deg=angles)
    if ammo=='CS':
        if not 45<=shell.bulletRicochetAt<=shell.bulletAlwaysRicochetAt<=90 or penetration>120:
            raise ValueError('SAP_outside_contact_atlas')
        out.update(bulletRicochetAt=shell.bulletRicochetAt,
                   bulletAlwaysRicochetAt=shell.bulletAlwaysRicochetAt)
    return out


def profile(mount, component, alternate):
    mods=plain(alternate.modifiers) if alternate else {}
    reload=alternate.fullReloadTime if alternate else mount.shotDelay
    maximum=min(component.maxDist*mods.get('GMMaxDist',1.),mods.get('GMMaxDistAbsoluteCap',float('inf')))
    raw=dict(sigma=component.sigmaCount,max_range_m=maximum,taper=component.taperDist,
             reload_s=reload,spread=mods.get('GMIdealRadius',1.),
             alternate=bool(alternate),salvo_count=alternate.shotsCount if alternate else 1,
             **{n:getattr(mount,n)for n in DISPERSION})
    if (not all(isfinite(v)and v>0 for k,v in raw.items() if k!='alternate')
            or raw['idealRadius']<raw['minRadius'] or raw['delim']>=1):
        raise ValueError('invalid_dispersion')
    return raw


def visibility_tables(entry, spec, refs, shells, folder, existing_arcs):
    # Flight time and terrain curves use the same independently cross-checked
    # integration as the registered fleet, with one file per physical curve.
    hull=spec['A_Hull']
    groups={}
    for key,shape in entry['rounds'].items():
        item=shells[key]
        params=tuple(item[n] for n in PHYSICS)
        groups.setdefault(params,[]).append(int(key))
    for members in groups.values():
        ids=sorted(members,key=lambda i:(entry['rounds'][str(i)]['alternate'],i))
        aid=ids[0]
        item=shells[str(aid)]
        if aid not in existing_arcs:
            h=round(median(2*hull['size'][2]*hull['POSITIONS'][k][2] for k in entry['hardpoints']),4)
            other=refs[item['name']]
            # Only integrate ranges with valid flight-time support. The
            # ranging and firing contracts reject trajectories over 15 s.
            limit=next((i for i,t in enumerate(other['TRAJECTORY']['flightTime'])
                        if i and (not t or t>16.)),len(other['TRAJECTORY']['flightTime']))
            other=dict(other,TRAJECTORY=dict(other['TRAJECTORY'],
                              flightTime=other['TRAJECTORY']['flightTime'][:limit]))
            arc=table(item,h,other,destroyer=True)
            arc['height_source']='normalized hardpoint position x hull height x 2, estimated'
            save(folder/'ballistics'/BUILD/f'{aid}.json',arc)
        for i in ids:
            entry['rounds'][str(i)]['arc_id']=aid


def build(reference,out):
    blob=(ROOT/'assets/parameters'/BUILD/'GameParams.pickle').read_bytes()
    source=hashlib.sha256(blob).hexdigest()
    catalog=json.loads((ROOT/'output/live-expanded-ship-catalog.json').read_bytes())
    fleet=json.loads((ROOT/'assets/fleet/weapons.json').read_bytes())
    other=reference.read_bytes()
    pinned=fleet['sector_reference']['sha256']
    if (any(x['build']!=BUILD or x['source_sha256']!=source for x in (catalog,fleet))
            or hashlib.sha256(other).hexdigest()!=pinned):
        raise ValueError('unbound client or independent ballistic reference')
    # Entries already owned by build_fleet_weapons are independent inputs.
    # Never test for file existence in the previous build's output folder.
    legacy=json.loads((ROOT/'experiments/destroyers/catalog.json').read_bytes())
    if (legacy['source_sha256']!=source or legacy['sector_reference']['sha256']!=pinned
            or legacy['build']!=BUILD):
        raise ValueError('unbound destroyer ballistic catalog')
    existing_arcs={ship['main']['he_id'] for ship in legacy['ships'].values()}
    db=decode_parameters(blob)
    data=json.loads(other)
    refs={t['name']:t for t in data['Projectile']}
    hull_refs={t['id']:t for t in data['Ship']}
    ships, rounds, misses={}, {}, {}
    for pid,s in sorted(catalog['ships'].items()):
        ship=db[s['name']]
        if ship.id!=int(pid):
            raise ValueError('own hull mismatch')
        variants={}
        for component in s['batteries']['artillery']:
            if not component['mounts']:
                continue
            guns=getattr(ship,component['component'])
            names=sorted(m['hardpoint']for m in component['mounts'])
            mounts=[getattr(guns,n)for n in names]
            switch=getattr(guns,'SwitchableModeArtilleryModule',None)
            for mode in (None,switch) if switch else (None,):
                ammunition=mode.secondaryAmmoList if mode else mounts[0].ammoList
                for name in ammunition:
                    shell=db[name]
                    if shell.ammoType not in ('HE','CS'):
                        continue
                    key=str(shell.id)
                    try:
                        if not mode and any(name not in m.ammoList for m in mounts):
                            raise ValueError('mixed_battery')
                        desc=projectile(shell,refs.get(name))
                        gun=profile(mounts[0],guns,mode)
                        if any(profile(m,guns,mode)!=gun for m in mounts[1:]):
                            raise ValueError('mixed_dispersion')
                    except ValueError as error:
                        misses[pid+':'+key]=str(error)
                        continue
                    rounds[key]=desc
                    variants.setdefault(key,[]).append((gun,names))
        bound={}
        for key,opts in variants.items():
            if any(opt!=opts[0]for opt in opts):
                misses[pid+':'+key]='ambiguous_equipment'
                continue
            bound[key]=opts[0][0]
        if not bound:
            continue
        entry=dict(kind=s['kind'],rounds=bound)
        if int(pid) in ARC_BATTERIES:
            entry['hardpoints']=variants[next(iter(bound))][0][1]
            visibility_tables(entry,hull_refs[int(pid)],refs,rounds,out,existing_arcs)
            del entry['hardpoints']
        ships[pid]=entry
    for pid,record in fleet['ships'].items():
        expected={str(item['id'])for item in record['shells'].values() if item['ammoType'] in ('HE','CS')}
        if not expected or not expected<=set(ships.get(pid,{}).get('rounds',{})):
            raise ValueError('missing registered HE/SAP round '+pid)
    if any(str(k) not in ships for k in ARC_BATTERIES):
        raise ValueError('missing development round')
    save(out/'fleet/fixed-ammo.json',dict(schema=1,build=BUILD,source_sha256=source,
          reference_sha256=pinned,rounds=rounds,ships=ships,missing=misses))
    print('bound',len(ships),'hulls',len(rounds),'rounds',len(misses),'omissions')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reference',type=Path)
    parser.add_argument('--output',default=ROOT/'assets',type=Path)
    args=parser.parse_args()
    build(args.reference,args.output)
