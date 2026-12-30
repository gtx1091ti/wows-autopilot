"""Offline first-contact HE heights for the knife role. No client or input hooks."""
import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
from numba import njit

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.build_armor_exposure import (BUILD,DX,DY,METRES,Resources,first_faces,inflate,decode_parameters)
from tools.build_cruiser_he import profile,FITS
from tools.fit_shell_arcs import fly
from wows_autopilot.destroyer_he import heights,DISTANCES,BEARINGS,LEVELS,BASE
from wows_autopilot.fleet_weapons import battery
from wows_autopilot.ship_identity import KNIFE_SHIPS


@njit
def score(plates,offsets,sigma,radius,vertical,pen):
    """Require support on both sides, under narrower and wider dispersion."""
    worst=np.full(LEVELS,1.)
    contact=np.full(LEVELS,1.)
    total=np.zeros(LEVELS)
    nx=(plates.shape[2]-1)//2
    ny=(plates.shape[1]-1)//2
    for scale in (.78,1.,1.2):
        ax=radius*scale
        ay=vertical*scale
        for side in range(2):
            hit=np.zeros(LEVELS)
            soft=np.zeros(LEVELS)
            for i,y in enumerate(offsets):
                weight=0.
                for j in range(math.ceil((y-ay)/DY),math.floor((y+ay)/DY)+1):
                    v=((j*DY-y)/ay)**2
                    edge=math.floor(math.sqrt(max(0.,1.-v))*ax/DX)
                    for k in range(-edge,edge+1):
                        w=math.exp(-.5*sigma**2*(v+(k*DX/ax)**2))
                        weight+=w
                        if abs(j)>ny or abs(k)>nx:continue
                        mm=plates[side,ny+j,nx+k]
                        if mm>0.:
                            hit[i]+=w
                            if mm<=pen:soft[i]+=w
                hit[i]/=max(1.e-12,weight)
                soft[i]/=max(1.e-12,weight)
            for i in range(LEVELS):
                delta=soft[i]-soft[BASE]
                total[i]+=delta
                worst[i]=min(worst[i],delta)
                contact[i]=min(contact[i],hit[i]-hit[BASE])
    # Stay close to the default on noisy, asymmetric or near-tied surfaces.
    best,gain=BASE,0.
    for i in range(LEVELS):
        g=total[i]/6.+.25*min(0.,contact[i])
        if worst[i]>.005 and contact[i]>=-.10 and g>gain+.005:
            best,gain=i,g
    return best


def ballistics(gp,cat):
    for pid in sorted(KNIFE_SHIPS):
        ship=cat[str(pid)]
        ammo=battery(pid)['shells']['HE']
        shot=gp[ammo['name']]
        if shot.id!=ammo['id'] or shot.ammoType!='HE':raise ValueError('unbound HE')
        options=[b for b in ship['batteries']['artillery'] if b['mounts']]
        b,=options
        item=getattr(gp[ship['name']],b['component'])
        turret=getattr(item,b['mounts'][0]['hardpoint'])
        curve=json.loads((ROOT/'assets/ballistics'/BUILD/(str(shot.id)+'.json')).read_bytes())
        assert curve['build']==BUILD and curve['ammo_id']==shot.id and curve['rangesKm'][-1]>=max(DISTANCES)
        angles=np.interp(DISTANCES,curve['rangesKm'],curve['elevationDeg'])
        x,_,_,fall=fly(angles,curve['gun_height_m'],9.8,1.,shot.bulletSpeed,shot.bulletMass,
                       shot.bulletDiametr,shot.bulletAirDrag,impact=True)
        if max(abs(x/1000.-DISTANCES))>.002:raise ValueError('inconsistent DD reach')
        spreads=[]
        for d,a in zip(DISTANCES,fall):
            m=d*1000
            radius=m*(turret.idealRadius-turret.minRadius)/turret.idealDistance+turret.minRadius*30*min(1.,m/item.taperDist)
            factor=np.interp(m/item.maxDist,[0,turret.delim,1.],
                             [turret.radiusOnZero,turret.radiusOnDelim,turret.radiusOnMax])
            spreads.append((a,radius,radius*factor))
        # TE uses the same projectile at a different fitted dispersion range.
        # Keep the hull in the lookup key and de-duplicate only identical grids.
        yield f'{pid}:{shot.id}',item.sigmaCount,shot.alphaPiercingHE,spreads


def measure(mesh,kind,deck,gun):
    tri,normals,codes,values,nx,ny=mesh
    aid,sigma,mm,spreads=gun
    grids={name:[] for name,_,_ in FITS}
    for fall,radius,vertical in spreads:
        offsets=np.array(heights(kind,deck))*METRES/15.*math.cos(math.radians(fall))
        for angle in BEARINGS:
            sides=np.stack([values[first_faces(tri,normals,codes,angle,fall,side,nx,ny)&63] for side in (-1.,1.)])
            for name,spread,pen in FITS:
                grids[name].append(str(score(sides,offsets,sigma,radius*spread,vertical*spread,mm*pen)))
    return {k:''.join(v) for k,v in grids.items()}


def build(game,out):
    raw=(ROOT/'assets/parameters'/BUILD/'GameParams.pickle').read_bytes()
    sha=hashlib.sha256(raw).hexdigest()
    cat=json.loads((ROOT/'output/live-expanded-ship-catalog.json').read_bytes())
    idx=json.loads((ROOT/'assets/fleet/fire-sections.json').read_bytes())
    if any(a['build']!=BUILD or a['source_sha256']!=sha for a in (cat,idx)):
        raise ValueError('source mismatch')
    gp=decode_parameters(raw)
    guns=list(ballistics(gp,cat['ships']))
    doc={uid:dict(penetration_mm=mm,fits={name:{}for name,_,_ in FITS})for uid,_,mm,_ in guns}
    packages={}
    for index in sorted((game/'bin'/BUILD/'idx').glob('vehicles*.idx')):
        package=Resources(game,BUILD,index.stem)
        for key in package.files:
            if '/ship/'in key and key.endswith('.geometry'):packages.setdefault(key,package)
    if not packages:raise ValueError('missing geometry sources')
    seen={}
    for pid,signature in sorted(idx['ships'].items()):
        s=cat['ships'][pid]
        states=[getattr(gp[s['name']],h['component'])for h in s['hull_variants']]
        if not states:continue
        v=states[0]
        if not v.deckHeight or any((k.armor,k.model,k.deckHeight)!=(v.armor,v.model,v.deckHeight)for k in states):continue
        key=(signature,tuple(sorted(v.armor.items())),v.deckHeight,s['kind'])
        if key not in seen:
            path=v.model.removesuffix('.model')+'.geometry'
            data=inflate(packages[path].read(path))
            if hashlib.sha256(data).hexdigest()!=signature:raise ValueError('geometry mismatch '+pid)
            mesh=profile(data,v)
            tables={}
            seen[key]={}
            for gun in guns:
                signature=(gun[1],gun[2],tuple(gun[3]))
                if signature not in tables:
                    tables[signature]=measure(mesh,s['kind'],v.deckHeight,gun)
                seen[key][gun[0]]=tables[signature]
            if len(seen)%25==1:print(len(seen),'distinct hulls',pid,flush=True)
        for uid,tables in seen[key].items():
            for name,table in tables.items():doc[uid]['fits'][name][pid]=table
    result=dict(schema=2,build=BUILD,source_sha256=sha,ranges=DISTANCES,angles=BEARINGS,
                levels=LEVELS,batteries=doc)
    out.write_text(json.dumps(result,allow_nan=False,separators=(',',':'),sort_keys=True)+'\n',encoding='ascii')
    print(len(seen),'distinct hulls',len(doc[guns[0][0]]['fits']['standard']),'ships')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--game',type=Path,required=True)
    p.add_argument('--out',type=Path,default=ROOT/'assets/fleet/destroyer-he.json')
    a=p.parse_args()
    build(a.game,a.out)
