"""Build the fixed-penetration point policies. Offline or pre-battle preparation, no client IO.

Integrate the same local-face response and dispersion as fixed_aim at
build time. Runtime needs only a few neighbouring decisions. The plain
NumPy path is retained as an oracle and for uncatalogued fitted batteries.
"""
from argparse import ArgumentParser
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
import json
import math
from pathlib import Path
import sys

import numpy as np
from numba import njit
import zstandard as zstd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot import plate_views as atlas
from wows_autopilot.fixed_aim import (_footprint, _projected, _response,
    POINTS)
from wows_autopilot.aim_policies import signature,profile_key
from wows_autopilot.fixed_ammo import catalog, fixed_round
from wows_autopilot.fleet_weapons import BUILD
from wows_autopilot.section_evidence import STRUCTURE
from wows_autopilot.main_factory import load_main_models

def profiles():
    """Deduplicate by *physical* and fitted equivalence, never by ship name."""
    data=catalog()
    fleet=json.loads((ROOT/'assets/fleet/weapons.json').read_bytes())
    modules=json.loads((ROOT/'assets/fleet/loadout-effects.json').read_bytes())['fire_controls']
    shots={}
    for pid,own in sorted(data['ships'].items()):
        for aid,gun in sorted(own['rounds'].items()):
            if pid not in fleet['ships'] and 'arc_id' not in gun:
                continue
            base=fixed_round(int(pid),int(aid))
            extensions=[1.,1.2] if own['kind']=='Destroyer' else [1.,1.16]
            if pid in modules:
                extensions.append(1.10)
            for coef in extensions:
                for spread in (1.,.93):
                    for pen in (1.,1.25) if base.kind=='HE' else (1.,):
                        fitted=replace(base,range_km=base.range_km*coef,
                                spread=base.spread*spread,penetration_mm=base.penetration_mm*pen)
                        shots.setdefault((profile_key(fitted),fitted.range_km),fitted)
    return [shots[k] for k in sorted(shots)]


def distances(shell):
    max_km=min(len(shell.fall),math.ceil(shell.range_km*2)/2)
    return [i/4 for i in range(1,int(4*max_km)+1)
            if (i<=4 or i%2==0 and i<=56 or i%4==0 or i==4*max_km)
            and shell.pattern(i/4)[2]<=atlas.FALL[-1]]


def plan(shells,wide=False):
    # Group integrations by view and thickness test. Cache each response
    # plane once for all the gun fits/ranges which need the same test.
    tasks=defaultdict(list)
    values=[]
    masks={}
    weights=[]
    sigmas={}
    u=v=None
    offsets=[0]
    for shell in shells:
        response_key=(shell.kind,shell.caliber_mm if shell.kind=='CS' else 0.,
                      shell.penetration_mm,shell.ricochet_start,shell.ricochet_always)
        if response_key not in masks:
            masks[response_key]=len(values)
            response=_response(shell) if shell.kind=='CS' else np.ones(91)
            values.append(np.r_[shell.penetration_mm, response_key[1]/14.3, response])
        if shell.sigma not in sigmas:
            sigmas[shell.sigma]=len(weights)
            u,v,w=_footprint(shell.sigma,wide)
            weights.append(w)
        idx=offsets[-1]
        for km in distances(shell):
            rx,ry,d=shell.pattern(km)
            f=min(len(atlas.FALL)-2,int(np.searchsorted(atlas.FALL,d,side='right'))-1)
            mix=(d-atlas.FALL[f])/(atlas.FALL[f+1]-atlas.FALL[f])
            for k,t in ((f,1.-mix),(f+1,mix)):
                if t<=0:continue
                dx,dy=atlas.SPACING[k]
                tasks[k,masks[response_key]].append((idx,t,rx/dx,ry/dy,sigmas[shell.sigma]))
            idx+=1
        offsets.append(idx)
    jobs=[]
    tiles=[]
    for (k,m),items in sorted(tasks.items()):
        tiles.append((k,m,len(jobs),len(jobs)+len(items)))
        jobs.extend(items)
    return offsets,(np.asarray(values),np.asarray(tiles),np.asarray(jobs),
                    u.copy(),v.copy(),np.asarray(weights),np.asarray(atlas.SLOT),offsets[-1])


@njit(nogil=True, cache=True)
def integrate(shape,ends,plates,incidence,thickness,sections,anchors,values,tiles,jobs,u,v,weights,slot,nrows):
    """One integration per physical hull, battery/fit and grid position."""
    nb=len(slot)
    scores=np.zeros((2,nrows,nb,anchors.shape[-1]))
    grid=np.empty((np.max(shape[:,3])+3,np.max(shape[:,2])+3))
    worn=np.empty_like(grid)
    for b in range(nb):
        for tile in range(tiles.shape[0]):
            fall,mask,jstart,jend=tiles[tile]
            number=fall*nb+slot[b]
            x0,y0,width,height=shape[number]
            start=ends[number]-width*height
            response=values[mask]
            limit,overmatch=response[0],response[1]
            mirror=b>nb//2
            grid[:height+3,:width+3]=0.
            worn[:height+3,:width+3]=0.
            for y in range(height):
                for x in range(width):
                    pos=start+y*width+x
                    face=plates[pos]
                    mm=thickness[face&63]
                    if face&64 or mm<=0 or mm>limit:continue
                    col=width-x if mirror else x+1
                    grid[y+1,col]=1. if mm<overmatch else response[2+incidence[pos]]
                    worn[y+1,col]=grid[y+1,col]*(.5 if sections[pos]==STRUCTURE else 1.)
            for t in range(jstart,jend):
                row=int(jobs[t,0])
                alpha,rx,ry=jobs[t,1],jobs[t,2],jobs[t,3]
                weight=weights[int(jobs[t,4])]
                for p in range(anchors.shape[-1]):
                    cx=anchors[b,fall,0,p]-x0+1.
                    cy=anchors[b,fall,1,p]-y0+1.
                    total=discounted=0.
                    for j in range(len(u)):
                        sx=cx+rx*u[j]
                        sy=cy+ry*v[j]
                        if sx<0. or sx>=width+1 or sy<0. or sy>=height+1:continue
                        ix,iy=int(sx),int(sy)
                        ax,ay=sx-ix,sy-iy
                        lo=grid[iy,ix]*(1.-ax)+grid[iy,ix+1]*ax
                        hi=grid[iy+1,ix]*(1.-ax)+grid[iy+1,ix+1]*ax
                        total+=(lo*(1.-ay)+hi*ay)*weight[j]
                        lo=worn[iy,ix]*(1.-ax)+worn[iy,ix+1]*ax
                        hi=worn[iy+1,ix]*(1.-ax)+worn[iy+1,ix+1]*ax
                        discounted+=(lo*(1.-ay)+hi*ay)*weight[j]
                    scores[0,row,b,p]+=total*alpha
                    scores[1,row,b,p]+=discounted*alpha
    return scores


def measure(dim,keys,setup,root=ROOT):
    points=np.array([[_projected(dim,b,h,root)for h in range(len(atlas.FALL))]
                        for b in range(atlas.BEARINGS)])
    scores=None
    for key in keys:
        buffers=atlas._view(root,key)
        table=integrate(*buffers[:5],buffers[6],points,*setup)
        scores=table if scores is None else np.minimum(table,scores)
    return scores


def hulls():
    models=load_main_models(ROOT)
    batches=defaultdict(list)
    for pid,entry in sorted(atlas.manifest()['ships'].items()):
        dim=models[int(pid)].dimensions
        keys=tuple(sorted(set(entry['variants'].values())))
        batches[keys,dim.length,dim.deck_height,dim.waterline_height].append(pid)
    return [(models[int(ids[0])].dimensions,k[0],ids) for k,ids in batches.items()]


def he_points(he):
    """Winners and near ties for each HE dispersion profile."""
    # A direct extremity needs confirmed damage evidence and a current
    # motion uncertainty check. It cannot win the generic HE lookup.
    he[:,:,POINTS.index('bow')]=0.
    he[:,:,POINTS.index('stern')]=0.
    for b in range(atlas.BEARINGS):
        angle=b*atlas.STEP
        if min(angle,360-angle)<50.:
            he[:,b,POINTS.index('aft_mix')]=0.
        if abs(angle-180.)<50.:
            he[:,b,POINTS.index('forward_mix')]=0.
    top=np.argmax(he,axis=-1).astype('u1')
    peak=np.max(he,axis=-1,keepdims=True)
    mask=np.packbits((he>=.975*peak)&(peak>0),axis=-1,bitorder='little')[...,0]
    return np.stack((top.T,mask.T))


def encode(scores,he_count,wide):
    """SAP may use different subsets, so retain all eight scores."""
    he=he_points(scores[:he_count])
    broad=he_points(wide[:he_count])
    cs=np.rint(scores[he_count:]*255.).clip(0,255).astype('u1')
    guard=np.rint(wide[he_count:]*255.).clip(0,255).astype('u1')
    return he.tobytes()+broad.tobytes()+cs.T.tobytes()+guard.T.tobytes()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def build(out,workers=6):
    shots=sorted(profiles(),key=lambda s:s.kind!='HE')
    offsets,setup=plan(shots)
    _,guard=plan(shots,wide=True)
    he=offsets[sum(s.kind=='HE' for s in shots)]
    folder=ROOT/'assets/fleet'
    book=dict(schema=5,build=BUILD,angles=atlas.BEARINGS,points=POINTS,
        states=['fresh','structure_reduced'],
        he_count=he,sap_count=offsets[-1]-he,targets={},batteries={},hulls={},
        plate_sha256=digest((folder/'plate-views.json').read_bytes()),
        round_sha256=digest((folder/'fixed-ammo.json').read_bytes()))
    for start,shell in zip(offsets,shots):
        book['batteries'].setdefault(signature(shell),[]).append(dict(
            max_km=shell.range_km,start=start if shell.kind=='HE' else start-he,
            km=distances(shell)))
    def compile_one(item):
        dim,keys,ids=item
        summary=measure(dim,keys,setup)
        if (not np.isfinite(summary).all() or summary.min()<0. or summary.max()>1.00000001):
            raise ValueError('invalid dispersion integral')
        wide=measure(dim,keys,guard)
        raw=b''.join(encode(data,he,sensitivity)for data,sensitivity in zip(summary,wide))
        return zstd.ZstdCompressor(level=14).compress(raw)
    dst=out/'aim-policies'
    dst.mkdir(parents=True,exist_ok=True)
    groups={}
    for dim,keys,ids in hulls():
        shape=[dim.length,dim.deck_height,dim.waterline_height]
        identity=digest(json.dumps([keys,shape]).encode('ascii'))
        groups[identity]=(dim,keys,ids)
        for pid in ids:
            book['targets'][pid]=identity
    print(len(groups),'hulls',len(shots),'battery fits',offsets[-1]*atlas.BEARINGS,'knots/hull',flush=True)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        # Bound the number of outstanding full integration matrices by workers.
        jobs={k:pool.submit(compile_one,groups[k])for k in sorted(groups)}
        for prefix in '0123456789abcdef':
            with (dst/(prefix+'.bin')).open('wb') as stream:
                for key in sorted(k for k in jobs if k[0]==prefix):
                    dim=groups[key][0]
                    block=jobs[key].result()
                    book['hulls'][key]=dict(offset=stream.tell(),sha256=digest(block),
                        size=len(block),dimensions=[dim.length,dim.deck_height,dim.waterline_height])
                    stream.write(block)
            print(prefix,len(book['hulls']),sum(x['size']for x in book['hulls'].values()),flush=True)
    if set(book['targets'])!=set(atlas.manifest()['ships']):
        raise ValueError('uncompiled target')
    (out/'aim-policies.json').write_bytes((json.dumps(book,allow_nan=False,sort_keys=True,
                            separators=(',',':'))+'\n').encode('ascii'))


if __name__=='__main__':
    parser=ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'assets/fleet')
    parser.add_argument('--workers',type=int,default=6)
    args=parser.parse_args()
    build(args.output,args.workers)
