"""Measure coarse collision sections from the installed client, offline only.

Each station stores a single maximum half-width per height in decimetres.
No textures, models, triangle positions or material tables are emitted.
Reject ambiguous hulls rather than reusing a nearby ship's measurements.
"""
from __future__ import annotations

import argparse
from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path
import sys
import zlib

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.armor_geometry import parse_armor
from wows_autopilot.artillery_packets import BUILD, METRES
from wows_autopilot.gameparams import decode_parameters
from wows_autopilot.ship_identity import PORT_SHIPS

STEP = 3
LEVEL = 1


def sections(triangles):
    """Sample lateral extent on a longitudinal × vertical lattice."""
    a=np.asarray(triangles,dtype=float)
    if not len(a) or a.shape[1:]!=(3,3) or not np.isfinite(a).all():
        raise ValueError('nonempty numerical triangles required')
    a=a[:,:,[1,0,2]].copy()
    a[:,:,0]/=LEVEL
    a[:,:,2]/=STEP
    extent=int(np.ceil(np.abs(a[:,:,2]).max()))+2
    levels=int(np.ceil(a[:,:,0].max()))+2
    if not 2<extent<=256 or not 4<levels<=256:
        raise ValueError('unsupported hull dimensions')
    grid=np.zeros((extent*2+1,levels))
    for p in a:
        v,u,w=p
        dx,dz=u[0]-v[0],u[2]-v[2]
        ex,ez=w[0]-v[0],w[2]-v[2]
        det=dx*ez-ex*dz
        if abs(det)<1e-6:
            continue
        low=max(0,int(np.ceil(p[:,0].min())))
        high=min(levels,int(np.floor(p[:,0].max()))+1)
        z0,z1=int(np.ceil(p[:,2].min())),int(np.floor(p[:,2].max()))+1
        if low>=high or z0>=z1:
            continue
        z,x=np.ogrid[z0:z1,low:high]
        b=((x-v[0])*ez-(z-v[2])*ex)/det
        c=((z-v[2])*dx-(x-v[0])*dz)/det
        beam=np.abs(v[1]+(u[1]-v[1])*b+(w[1]-v[1])*c)
        ok=(b>=-1e-6)&(c>=-1e-6)&(b+c<=1+1e-6)
        area=grid[z0+extent:z1+extent,low:high]
        np.maximum(area,np.where(ok,beam,0),out=area)
    # The maximum of adjacent stations preserves narrow appendages.
    padded=np.pad(grid,1)
    wide=np.maximum.reduce([padded[i:i+len(grid),j:j+levels] for i in range(3) for j in range(3)])
    if not 0<float(wide.max())<200:
        raise ValueError('invalid transverse extent')
    return np.rint(wide*10).astype('<u2')


def build(game, target):
    from tools.extract_arena_assets import Resources, inflate
    raw=(ROOT/'assets/parameters'/BUILD/'GameParams.pickle').read_bytes()
    doc=json.loads((ROOT/'output/live-expanded-ship-catalog.json').read_bytes())
    if doc['source_sha256']!=sha256(raw).hexdigest() or doc['build']!=BUILD:
        raise ValueError('same-build parameter catalog required')
    gp=decode_parameters(raw)
    # Locate installed hulls without table entries keyed to particular ships.
    index={}
    for f in sorted((Path(game)/'bin'/BUILD/'idx').glob('vehicles*.idx')):
        archive=Resources(game,BUILD,f.stem)
        for path in archive.files:
            if '/ship/' in path and path.endswith('.geometry'):
                index.setdefault(path,archive)
    templates={}
    by_ship={}
    seen={}
    unavailable={}
    for pid in sorted(doc['ships']):
        fact=doc['ships'][pid]
        ship=gp[fact['name']]
        variants=[getattr(ship,v['component']) for v in fact['hull_variants']]
        models={v.model for v in variants}
        if len(models)!=1:
            unavailable[pid]='multiple_models'
            continue
        model,=models
        path=model.removesuffix('.model')+'.geometry'
        if path not in index:
            unavailable[pid]='missing_resource'
            continue
        try:
            if path not in seen:
                data=inflate(index[path].read(path))
                digest=sha256(data).hexdigest()
                surfaces=parse_armor(data,variants[0].armor)
                triangles=[row['vertices'] for group in surfaces for row in group['triangles']
                           if (row.get('thickness_mm') or 0)>0]
                widths=sections(np.asarray(triangles)*METRES)
                seen[path]=(digest,widths)
            digest,widths=seen[path]
            # No inferred scale conversion on a mismatched physical model.
            beam=max(v.size[1]for v in variants)
            if not .80*beam<=widths.max()/10<=1.25*beam:
                unavailable[pid]='inconsistent_width'
                continue
            if digest not in templates:
                payload=widths.tobytes()
                templates[digest]=dict(rows=widths.shape[0],cols=widths.shape[1],
                      data=b64encode(zlib.compress(payload,9)).decode('ascii'),sha256=sha256(payload).hexdigest())
            by_ship[pid]=digest
        except (ValueError,TypeError,AttributeError,KeyError,zlib.error) as exc:
            unavailable[pid]=type(exc).__name__
        if len(by_ship)%100==0 and by_ship:
            print(len(by_ship),'bound',len(templates),'unique',flush=True)
    if not set(map(str,PORT_SHIPS)).issubset(by_ship):
        raise ValueError('unmeasured duty hulls '+str({k:v for k,v in unavailable.items()if int(k) in PORT_SHIPS}))
    result=dict(schema=1,build=BUILD,source_sha256=doc['source_sha256'],station_m=STEP,level_m=LEVEL,
                ships=by_ship,sections=templates,unavailable=unavailable)
    target.write_bytes((json.dumps(result,sort_keys=True,separators=(',',':'))+'\n').encode('ascii'))
    print(len(by_ship),'ships',len(templates),'sections',len(unavailable),'fallbacks',target.stat().st_size,'bytes')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--game',type=Path,required=True)
    parser.add_argument('--out',type=Path,default=ROOT/'assets/fleet/fire-sections.json')
    args=parser.parse_args()
    build(args.game,args.out)
