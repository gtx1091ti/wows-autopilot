"""Measure close-range HE aim alternatives off line, in the local development tree.

Only dimensionless corrections for agreed hulls and ammunition are shipped.
This is a first-contact test of the *fixed* hull, not a damage simulator.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.build_armor_exposure import (BUILD,DX,DY,METRES,Resources,decode_parameters,
    first_faces,inflate,materials,parse_armor)
from wows_autopilot.coarse_aim_points import ShipDimensions
from wows_autopilot.impact_aim_policy import cruiser_he_region

FLEET=ROOT/'assets/fleet'
RANGES=(2,3,4,5,6,8,10)
ANGLES=(0,5,*range(10,171,10),175,180)
# Map distances use 30 m per native unit. The references used by relative_lead
# use physical ship dimensions, 15 m per native unit.
SCALE=METRES/15.
LEVELS=(0.,.25,.5,.75,1.)
LIFT=3.
# Build 13699633. Horizontal accuracy upgrade, IFHE and their combination.
# These alter the footprint/penetration, never the physical flight curve.
FITS=(('standard',1.,1.),('aim',.93,1.),('ifhe',1.,1.25),('aim_ifhe',.93,1.25))


def measure(hull,dim,g,ammo,curve,km,bearing):
    tri,normals,codes,values,nx,ny=hull
    angle=math.radians(bearing)
    fall=float(np.interp(km,np.arange(1,len(curve['fall'])+1)*.5,curve['fall']))
    b=math.radians(fall)
    signed=1 if bearing<=90 else -1
    pose=dict(aspect_degrees=min(bearing,180-bearing),range_km=km,
              exposed_end='bow' if signed>0 else 'stern')
    _,y,z=cruiser_he_region('Battleship',pose,dim)['anchor_m']
    metres=km*1000
    # Same axes as gunnery.dispersion(). Re-evaluate both narrower and wider
    # patterns; a gain from a single raster row is not enough to move the aim.
    radius=metres*(g['idealRadius']-g['minRadius'])/g['idealDistance']+g['minRadius']*30*min(1,metres/g['taper'])
    factor=np.interp(metres/g['maxRange'],[0,g['delim'],1],[g['radiusOnZero'],g['radiusOnDelim'],g['radiusOnMax']])
    heights=y+(dim.deck_height+LIFT-y)*np.array(LEVELS)
    longitudes=z*(1-np.array(LEVELS))
    x0=-SCALE*longitudes*math.sin(angle)
    y0=SCALE*(heights*math.cos(b)-longitudes*math.cos(angle)*math.sin(b))
    # Evaluate both sides independently. Missing thickness and off-hull cells
    # never earn credit. Include the empty water/sky area in the denominator.
    xx=np.arange(math.floor((x0.min()-radius*1.2)/DX),math.ceil((x0.max()+radius*1.2)/DX)+1)
    yy=np.arange(math.floor((y0.min()-radius*factor*1.2)/DY),math.ceil((y0.max()+radius*factor*1.2)/DY)+1)
    valid=np.ix_(np.abs(yy)<=ny,np.abs(xx)<=nx)
    planes=[]
    for port in (-1.,1.):
        raster=first_faces(tri,normals,codes,bearing,fall,port,nx,ny)
        mm=np.zeros((len(yy),len(xx)))
        mm[valid]=values[raster[np.ix_(ny+yy[np.abs(yy)<=ny],nx+xx[np.abs(xx)<=nx])]&63]
        planes.append(mm)
    d2=(((xx[None,None,:]*DX-x0[:,None,None])/radius)**2+
        ((yy[None,:,None]*DY-y0[:,None,None])/(radius*factor))**2).reshape(len(LEVELS),-1)
    result={}
    for name,dispersion,penetration in FITS:
        masks=[p for mm in planes for p in (mm>0,(mm>0)&(mm<=ammo['alphaPiercingHE']*penetration))]
        matrix=np.array(masks).reshape(4,-1).astype(float)
        result[name]=best_level(matrix,d2/(dispersion*dispersion),g['sigma'])
    return result


def best_level(matrix,d2,sigma):
    gains=[]; hits=[]
    for scale in (.78,1.,1.2):
        w=np.where(d2<=scale*scale,np.exp(-.5*sigma**2*d2/scale**2),0.)
        w/=np.maximum(w.sum(axis=1,keepdims=True),1.e-10)
        # No penalty for a shatter replaced by a penetration, but avoid
        # buying this by sending much of the salvo over the superstructure.
        p=matrix@w.T
        diff=p-p[:,0:1]
        gains.extend(diff[1::2]);hits.extend(diff[::2])
    worst=np.min(gains,axis=0)
    hit=np.min(hits,axis=0)
    reward=np.mean(gains,axis=0)+.22*np.minimum(0,hit)
    score=np.where((worst>=.015)&(hit>=-.12)&(reward>=.035),reward,0.)
    return int(np.argmax(score))


def profile(data,v):
    records=[t for g in parse_armor(data,v.armor) for t in g['triangles']]
    tri=np.array([t['vertices'] for t in records],dtype=float)*METRES
    mm=np.array([t['thickness_mm'] or 0. for t in records],float)
    normals,codes,values=materials(tri,mm,np.array([t['material_key'] for t in records]))
    nx=math.ceil(np.linalg.norm(tri[:,:,[0,2]],axis=2).max()/DX)+1
    ny=math.ceil(np.linalg.norm(tri,axis=2).max()/DY)+1
    return tri,normals,codes,np.asarray(values),nx,ny


def sources(game):
    raw=(ROOT/f'assets/parameters/{BUILD}/GameParams.pickle').read_bytes()
    digest=hashlib.sha256(raw).hexdigest()
    guns=json.loads((FLEET/'gunnery.json').read_bytes())
    index=json.loads((FLEET/'fire-sections.json').read_bytes())
    cat=json.loads((ROOT/'output/live-expanded-ship-catalog.json').read_bytes())
    roles=json.loads((FLEET/'roles.json').read_bytes())
    assert all(q['build']==BUILD and q['source_sha256']==digest for q in (guns,index,cat))
    assert roles['build']==BUILD and guns['step_km']==.5
    weapons={}
    for ship in roles['roles']['secondary_cruiser']['ships']:
        for g in guns['ships'][str(ship)]:
            for aid in g['ammo']:
                a=guns['shells'][str(aid)]
                if a['ammoType']!='HE':continue
                v=(g,a,guns['curves'][a['curve']])
                if aid in weapons:
                    assert all(g[key]==weapons[aid][0][key]for key in ('sigma','maxRange','taper','idealRadius',
                        'minRadius','idealDistance','delim','radiusOnZero','radiusOnDelim','radiusOnMax'))
                weapons[aid]=v
    packages={}
    for idx in sorted((game/'bin'/BUILD/'idx').glob('vehicles*.idx')):
        a=Resources(game,BUILD,idx.stem)
        for key in a.files:
            if '/ship/' in key and key.endswith('.geometry'):packages.setdefault(key,a)
    return decode_parameters(raw),weapons,index['ships'],cat['ships'],packages,digest


def build(game,out):
    gp,ammo,geometry,catalog,packages,digest=sources(game)
    families={name:{str(i):{} for i in sorted(ammo)} for name,_,_ in FITS}
    seen={};count=0
    for pid,s in sorted(catalog.items()):
        if s['kind']!='Battleship' or pid not in geometry:continue
        vs=[getattr(gp[s['name']],x['component']) for x in s['hull_variants']]
        if not vs:continue
        v=vs[0];length=s['hull_variants'][0]['length_m']
        if not all(t.armor==v.armor and t.model==v.model and t.deckHeight==v.deckHeight
                   and fact['length_m']==length for t,fact in zip(vs,s['hull_variants'])):continue
        if not length or not v.deckHeight:continue
        key=(geometry[pid],tuple(sorted(v.armor.items())),length,v.deckHeight)
        if key not in seen:
            path=v.model.removesuffix('.model')+'.geometry'
            data=inflate(packages[path].read(path))
            if hashlib.sha256(data).hexdigest()!=geometry[pid]:raise ValueError(pid)
            d=ShipDimensions(length,v.deckHeight,parameter_id=int(pid))
            hull=profile(data,v)
            seen[key]={}
            for aid,args in ammo.items():
                grid=[]
                for km in RANGES[:-1]:
                    grid.extend(measure(hull,d,*args,km,a) for a in ANGLES)
                for name,_,_ in FITS:
                    levels=[v[name] for v in grid]+[0]*len(ANGLES)
                    if any(levels):seen[key][name,str(aid)]=''.join(map(str,levels))
        for (name,aid),grid in seen[key].items():families[name][aid][pid]=grid
        count+=1
        if count%30==0:print(count,len(seen),flush=True)
    tables=families.pop('standard')
    doc=dict(schema=1,build=BUILD,source_sha256=digest,kind='Battleship',ranges=RANGES,angles=ANGLES,
             lift_m=LIFT,levels=LEVELS,measured=count,tables=tables,loadouts=families)
    out.write_bytes((json.dumps(doc,sort_keys=True,separators=(',',':'))+'\n').encode('ascii'))
    print('measured',count,'profiles',len(seen),'nonzero',{k:len(v)for k,v in tables.items()})

if __name__=='__main__':
    args=argparse.ArgumentParser()
    args.add_argument('--game',type=Path,required=True)
    args.add_argument('--out',type=Path,default=FLEET/'cruiser-he.json')
    a=args.parse_args();build(a.game,a.out)
