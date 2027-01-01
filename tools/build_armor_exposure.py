"""Measure first-contact armour from installed hulls. Used only during data preparation.

Build in the development environment with numpy and numba. The output is
a lookup of projected thickness, incidence and coarse zone. No model files,
triangles, textures, internal stacks or live client calls are required at run time.
"""
from __future__ import annotations

import argparse
from base64 import b64encode
import hashlib
import json
import math
from pathlib import Path
import sys
import zlib

import numpy as np
from numba import njit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.client_data.client_resources import Resources, inflate
from wows_autopilot.armor_geometry import parse_armor
from wows_autopilot.artillery_packets import BUILD, METRES
from wows_autopilot.gameparams import decode_parameters

DX, DY, DA = 5., 1.5, 3
FALL = (0, 3, 5, 7, 9, 12, 16, 21, 27, 34)
UNKNOWN = 7 << 13


@njit(nogil=True, cache=True)
def first_faces(tri, normal, codes, bearing, descent, port, nx, ny, dx=DX, dy=DY, behind=None, part_ids=None, hits=None, freeboard=0., length=0., hit_depth=None):
    """Project triangles perpendicular to a descending ray. Retain nearest face."""
    a = math.radians(bearing)
    b = math.radians(descent)
    sa, ca, sb, cb = math.sin(a), math.cos(a), math.sin(b), math.cos(b)
    depth = np.full((ny*2+1,nx*2+1),-1.e9)
    rear_depth = np.zeros_like(depth) if behind is not None else None
    image = np.zeros(depth.shape, np.uint16)
    uvw = np.empty((3,3))
    for n in range(len(tri)):
        for j in range(3):
            x, y, z = tri[n,j,0]*port, tri[n,j,1], tri[n,j,2]
            toward = x*sa+z*ca
            uvw[j,0] = (x*ca-z*sa)/dx
            uvw[j,1] = (y*cb-toward*sb)/dy
            uvw[j,2] = y*sb+toward*cb
        u, v, w = uvw[0]
        du1,dv1 = uvw[1,0]-u,uvw[1,1]-v
        du2,dv2 = uvw[2,0]-u,uvw[2,1]-v
        det = du1*dv2-du2*dv1
        if abs(det)<1e-10:
            continue
        dot = abs(normal[n,0]*port*sa*cb+normal[n,1]*sb+normal[n,2]*ca*cb)
        angle = round(math.degrees(math.acos(min(1.,dot))))
        word = (int(codes[n]) | (angle << 6)) if codes[n] else UNKNOWN
        for row in range(math.ceil(min(v,uvw[1,1],uvw[2,1])),math.floor(max(v,uvw[1,1],uvw[2,1]))+1):
            for col in range(math.ceil(min(u,uvw[1,0],uvw[2,0])),math.floor(max(u,uvw[1,0],uvw[2,0]))+1):
                r = ((col-u)*dv2-(row-v)*du2)/det
                s = ((row-v)*du1-(col-u)*dv1)/det
                if r< -1e-8 or s< -1e-8 or r+s>1+1e-8:
                    continue
                d = w+r*(uvw[1,2]-w)+s*(uvw[2,2]-w)
                if d*sb+row*dy*cb < 0:
                    continue
                ii,jj = row+ny,col+nx
                if ii<0 or jj<0 or ii>=depth.shape[0] or jj>=depth.shape[1]:
                    raise ValueError('screen bounds')
                part=0
                if hits is not None and codes[n]:
                    part=part_ids[n]&15
                    top=d*sb+row*dy*cb
                    if part==1 or part==7:
                        # Invert this same ray to recover the local
                        # fore/aft coordinate of its first contact.
                        z=(d*cb-row*dy*sb)*ca-col*dx*sa
                        if abs(z)>.18*length:
                            part=0
                        elif top<=min(.21*freeboard,2.1):
                            part=7
                        elif part==7 or top<.60*freeboard or top>1.12*freeboard:
                            part=0
                    elif (part==2 or part==3) and top<.25*freeboard:
                        part=0
                    part=part|(int(part_ids[n])&240)
                if d>depth[ii,jj]+1e-5:
                    if behind is not None and depth[ii,jj]>0:
                        behind[ii,jj]=image[ii,jj]
                        rear_depth[ii,jj]=depth[ii,jj]
                    image[ii,jj]=word
                    depth[ii,jj]=d
                    if hits is not None:
                        # The projected weather deck and side share a
                        # silhouette. Record only the foremost material.
                        hits[ii,jj]=part
                elif abs(d-depth[ii,jj])<=1e-5:
                    prev=int(image[ii,jj])
                    if (prev & 0xe03f)!=(word & 0xe03f):
                        image[ii,jj]=UNKNOWN
                        if hits is not None:hits[ii,jj]=0
                    else:
                        image[ii,jj]=min(prev,word)
                        if hits is not None and hits[ii,jj]!=part:hits[ii,jj]=0
                elif behind is not None and d>rear_depth[ii,jj]+1.e-5:
                    # Nearest distinct contact on the exposed half of the
                    # same ray. A far-side exit must not count as backing.
                    behind[ii,jj]=word
                    rear_depth[ii,jj]=d
                elif behind is not None and d>0. and abs(d-rear_depth[ii,jj])<=1.e-5:
                    if (int(behind[ii,jj])&0xe03f)!=(word&0xe03f):
                        behind[ii,jj]=UNKNOWN
    if hit_depth is not None:hit_depth[:,:]=depth
    return image


def materials(tri,mm,keys):
    normals=np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0])
    norms=np.linalg.norm(normals,axis=1)
    normals/=np.maximum(norms[:,None],1.e-10)
    values=sorted(set(mm.tolist())|{0.})
    if len(values)>64 or values[0]!=0. or not np.isfinite(mm).all():
        raise ValueError('unsupported plate thickness set')
    # Material families are for audit labels only. The selected value of
    # the outer face, not the zone name or the sum of layers, drives cost.
    ids=keys & 255
    side=(np.abs(normals[:,0])>.65)&(np.max(tri[:,:,1],axis=1)>0)&(
        np.min(tri[:,:,1],axis=1)<2.)&(np.abs(tri[:,:,0]).max(axis=1)>.55*np.max(tri[:,:,0]))
    belt=max(mm[side],default=math.inf)
    zones=np.full(len(tri),6)
    zones[np.isin(ids,[56,61,69,101,104])]=2
    zones[(zones==2)&(mm>=.65*belt)]=1
    zones[np.isin(ids,[48,49,93,94])]=3
    zones[np.abs(normals[:,1])>.72]=5
    zones[np.isin(ids,[89,90])]=4
    codes=np.where((mm>0)&(norms>1e-10),(zones<<13)|np.searchsorted(values,mm),0)
    return normals,codes,values


def measure(tri,mm,keys):
    if (tri.ndim!=3 or tri.shape[1:]!=(3,3) or not np.isfinite(tri).all() or
            not 0<np.abs(tri).max()<650 or len(tri)!=len(mm) or len(mm)!=len(keys)):
        raise ValueError('unverified ship geometry')
    normals,codes,values=materials(tri,mm,keys)
    nx=math.ceil(np.linalg.norm(tri[:,:,[0,2]],axis=2).max()/DX)+1
    ny=math.ceil(np.linalg.norm(tri,axis=2).max()/DY)+1
    levels=[]
    for descent in FALL:
        planes=[]
        content=bytearray()
        for bearing in range(0,181,DA):
            p,s=(first_faces(tri,normals,codes,bearing,descent,d,nx,ny)for d in (-1.,1.))
            # Common hull exposure only. Do not let a mirrored face stand
            # in for a different plate/attachment on the opposite side.
            screen=np.where((p&0xe03f)==(s&0xe03f),np.minimum(p,s),UNKNOWN)
            j,i=np.nonzero(screen)
            x,y=int(i.min()),int(j.min())
            area=screen[y:j.max()+1,x:i.max()+1].astype('<u2')
            planes.append([x-nx,y-ny,area.shape[1],area.shape[0],len(content)//2])
            content.extend(area.tobytes())
        levels.append(dict(planes=planes,bytes=len(content),sha256=hashlib.sha256(content).hexdigest(),
                           data=b64encode(zlib.compress(content,9)).decode('ascii')))
    return dict(mm=values,levels=levels)


def build(game,target):
    fleet=ROOT/'assets/fleet'
    raw=(ROOT/'assets/parameters'/BUILD/'GameParams.pickle').read_bytes()
    source=hashlib.sha256(raw).hexdigest()
    catalog=json.loads((ROOT/'output/live-expanded-ship-catalog.json').read_bytes())
    sections=json.loads((fleet/'fire-sections.json').read_bytes())
    roles=json.loads((fleet/'roles.json').read_bytes())
    if any(x['build']!=BUILD or x['source_sha256']!=source for x in (catalog,sections)) or roles['build']!=BUILD:
        raise ValueError('unverified parameters')
    gp=decode_parameters(raw)
    index={}
    for f in sorted((game/'bin'/BUILD/'idx').glob('vehicles*.idx')):
        archive=Resources(game,BUILD,f.stem)
        for key in archive.files:
            if '/ship/' in key and key.endswith('.geometry'):
                index.setdefault(key,archive)
    ships={}
    screens={}
    for pid in sorted({str(p) for r in roles['roles'].values() if r['solver']=='secondary_surface' for p in r['ships']}):
        fact=catalog['ships'][pid]
        ship=gp[fact['name']]
        variants=[getattr(ship,v['component']) for v in fact['hull_variants']]
        if len({v.model for v in variants})!=1 or not all(v.armor==variants[0].armor for v in variants):
            raise ValueError('ambiguous hull '+pid)
        path=variants[0].model.removesuffix('.model')+'.geometry'
        data=inflate(index[path].read(path))
        digest=hashlib.sha256(data).hexdigest()
        if sections['ships'][pid]!=digest:
            raise ValueError('hull does not match movement sections')
        faces=[t for g in parse_armor(data,variants[0].armor) for t in g['triangles']]
        tri=np.array([t['vertices'] for t in faces],dtype=float)*METRES
        mm=np.array([t['thickness_mm'] or 0. for t in faces],dtype='<f8')
        keys=np.array([t['material_key'] for t in faces])
        # Identical shape alone does not imply identical armour.
        key=hashlib.sha256(bytes.fromhex(digest)+mm.tobytes()).hexdigest()
        if key not in screens:
            screens[key]=measure(tri,mm,keys)
        ships[pid]=dict(hull=digest,screen=key)
    result=dict(schema=1,build=BUILD,source_sha256=source,step=[DX,DY,DA],falls=FALL,ships=ships,screens=screens)
    target.write_bytes((json.dumps(result,sort_keys=True,separators=(',',':'))+'\n').encode('ascii'))
    print(len(ships),'ships',len(screens),'independent armour profiles',target.stat().st_size,'bytes')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--game',type=Path,required=True)
    parser.add_argument('--out',type=Path,default=ROOT/'assets/fleet/armor-exposure.json')
    args=parser.parse_args()
    build(args.game,args.out)
