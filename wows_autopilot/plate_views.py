"""Read measured, first-contact features without loading the client's models."""
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import zstandard as zstd

from .fleet_weapons import BUILD, ROOT
from .section_evidence import NAMES

FALL=(0,1.25,2,3,4.5,6,10,15,21,28,36,46)
STEP=10
BEARINGS=360//STEP
# Preserve both sides. Store opposing views next to one another so the
# compressor can exploit symmetry without assuming the faces are equal.
ORDER=tuple(sorted(range(BEARINGS),key=lambda i:min(i,BEARINGS-i)))
SLOT=tuple(ORDER.index(i) for i in range(BEARINGS))
N=BEARINGS*len(FALL)
# Codes 1..8 in the first-contact survey. Zero is no direct witness.
PARTS=('upper_belt','bow','stern','deck','forward_deck','aft_deck','waterline_belt','superstructure')
# Narrow short-range patterns need finer physical sampling.
SPACING=tuple((4.,1.) if a<=4.5 else (8.,2.) for a in FALL)


@lru_cache(maxsize=2)
def manifest(root=ROOT):
    from .fleet_motion import catalogue
    data=json.loads((Path(root)/'assets/fleet/plate-views.json').read_bytes())
    if (data.get('schema')!=6 or data.get('build')!=BUILD or data.get('parts')!=list(PARTS)
            or data.get('compartments')!=list(NAMES)
            or data.get('source_sha256')!=catalogue(root)['source_sha256']
            or data.get('spacing')!=[list(s) for s in SPACING] or data.get('step')!=STEP
            or data.get('fall')!=list(FALL) or data.get('maximum_sap_mm')!=120
            or data.get('minimum_ricochet')!=45):
        raise ValueError('incompatible first-contact data')
    return data


@lru_cache(maxsize=8)
def _view(root,key):
    if len(key)!=64 or any(c not in '0123456789abcdef' for c in key):
        raise ValueError('invalid plate key')
    item=manifest(root)['planes'][key]
    size=item['raw_size']
    if not N*8<size<=16*1024*1024 or not 0<item['size']<=size or item['offset']<0:
        raise ValueError('invalid plate block size')
    path=Path(root)/'assets/fleet/plate-views'/(key[0]+'.bin')
    with path.open('rb') as stream:
        stream.seek(item['offset'])
        block=stream.read(item['size'])
    if (len(block)!=item['size'] or sha256(block).hexdigest()!=item['sha256']
            or zstd.frame_content_size(block)!=size):
        raise ValueError('unverified plate block')
    raw=zstd.ZstdDecompressor().decompress(block,max_output_size=size)
    shape=np.frombuffer(raw,dtype='<i2',count=N*4).reshape(N,4).astype(np.int64)
    if np.any(shape[:,2:]<=0):
        raise ValueError('empty view')
    ends=np.cumsum(shape[:,2]*shape[:,3])
    if len(raw)!=size or 8*N+4*ends[-1]!=size:
        raise ValueError('plate index mismatch')
    plates,incidence,backing,groups=np.frombuffer(raw,dtype=np.uint8,offset=N*8).reshape(4,-1)
    thickness=np.array(item['mm'],dtype=np.float64)
    if (thickness[0]!=0 or not np.isfinite(thickness).all() or np.any(np.diff(thickness)<=0)
            or (plates&63).max()>=len(thickness) or backing.max()>=len(thickness) or incidence.max()>90
            or groups.max()>=len(NAMES)):
        raise ValueError('invalid plate response')
    return shape,ends,plates,incidence,thickness,backing,groups


def contact_plane(root,key,bearing,fall,*,compartments=False):
    """Surface thickness, local incidence, protection, horizontal face and backing."""
    shape,ends,plates,incidence,thickness,backing,groups=_view(root,key)
    if not (0<=bearing<BEARINGS and 0<=fall<len(FALL)):
        raise ValueError('plate view outside measured envelope')
    number=fall*BEARINGS+SLOT[bearing]
    x,y,w,h=shape[number]
    i=slice(ends[number]-w*h,ends[number])
    stride=-1 if bearing>BEARINGS//2 else 1
    words=plates[i].reshape(h,w)[:,::stride]
    if compartments:
        return (x,y,thickness[words&63],incidence[i].reshape(h,w)[:,::stride],
                (words&64)!=0,groups[i].reshape(h,w)[:,::stride])
    return (x,y,thickness[words&63],incidence[i].reshape(h,w)[:,::stride],
            (words&64)!=0,(words&128)!=0,thickness[backing[i].reshape(h,w)[:,::stride]])


def plane(root,key,bearing,fall):
    # Neither HE nor SAP continues through a protection screen to the hull.
    # Normal casemate plating still counts even with a citadel behind it.
    x,y,mm,angles,protected,_,_=contact_plane(root,key,bearing,fall)
    mm[protected]=0.
    return x,y,mm,angles


@lru_cache(maxsize=2048)
def hull_keys(root,parameter,kind):
    """The enemy's module choice is generally unknown. Keep every distinct hull."""
    if type(parameter) is not int:
        return ()
    try:
        data=manifest(root)
        row=data['ships'].get(str(parameter))
        if not row or row['kind']!=kind:
            return ()
        keys=tuple(sorted(set(row['variants'].values())))
        if len(keys)>8 or not all(k in data['planes']for k in keys):
            return ()
        return keys
    except (OSError,KeyError,TypeError,ValueError):
        return ()


@lru_cache(maxsize=2)
def _panels(root):
    """Small per-part witnesses. Loading these never decompresses a hull raster."""
    db=manifest(root)
    count=len(db['planes'])
    data=(Path(root)/'assets/fleet/plate-views/panels.bin').read_bytes()
    size=count*N*len(PARTS)*2
    if (not 1<=count<=4096 or sha256(data).hexdigest()!=db['panel_sha256']
            or zstd.frame_content_size(data)!=size):
        raise ValueError('unverified hull panel survey')
    raw=zstd.ZstdDecompressor().decompress(data,max_output_size=size)
    body=np.frombuffer(raw,dtype='u1').reshape(count,BEARINGS,len(FALL),len(PARTS),2)
    if body[...,1].max()>90:
        raise ValueError('invalid panel incidence')
    return body


@lru_cache(maxsize=48)
def panel_grid(root,key):
    item=manifest(root)['planes'][key]
    return _panels(root)[item['section']],tuple(item['mm'])


def witnesses(root,key,bearing,down):
    """Return nominal thickness and local incidence, never a sum of plates.

    Use the nearest actual material. Interpolate angles only for the same
    thickness and named region. In particular, never interpolate the mm of
    an icebreaker into the adjacent ordinary bow.
    """
    from bisect import bisect_right
    grid,values=panel_grid(root,key)
    i=int(bearing/STEP)
    j=max(0,min(len(FALL)-2,bisect_right(FALL,down)-1))
    az=bearing/STEP-i
    el=(down-FALL[j])/(FALL[j+1]-FALL[j])
    a,b=i%BEARINGS,(i+1)%BEARINGS
    centre=grid[b if az>=.5 else a,j+int(el>=.5)].tolist()
    samples=((grid[a,j].tolist(),(1.-az)*(1.-el)), (grid[b,j].tolist(),az*(1.-el)),
             (grid[a,j+1].tolist(),(1.-az)*el), (grid[b,j+1].tolist(),az*el))
    out={}
    for p,(plate,angle) in enumerate(centre):
        if not plate:continue
        w=v=0.
        for group,weight in samples:
            if group[p][0]==plate:
                v+=group[p][1]*weight
                w+=weight
        out[PARTS[p]]=(values[plate],v/w if w else float(angle))
    return out


def warm(root,parameter,kind):
    for key in hull_keys(root,parameter,kind):
        try:
            _view(root,key)
        except (ValueError,KeyError,IndexError,OSError,zstd.ZstdError):
            return False
    return True
