"""Compiled WoWS HE/SAP point policies, indexed by opposing hull and fitted battery."""
from bisect import bisect_right
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import zstandard as zstd

from . import plate_views
from .fleet_weapons import BUILD
from .section_evidence import FRESH,STRUCTURE_REDUCED


def profile_key(shell):
    """Only point-relevant inputs. Neither a ship name nor reload is a selector."""
    return (shell.kind,shell.caliber_mm,shell.penetration_mm,shell.ricochet_start,
            shell.ricochet_always,shell.dispersion,shell.sigma,round(shell.spread,6),
            shell.physics,shell.fall)


def signature(shell):
    return sha256(json.dumps(profile_key(shell),separators=(',',':')).encode('ascii')).hexdigest()


@lru_cache(maxsize=2)
def manifest(root):
    folder=Path(root)/'assets/fleet'
    book=json.loads((folder/'aim-policies.json').read_bytes())
    from .fixed_aim import POINTS
    if (book.get('schema')!=5 or book.get('states')!=['fresh','structure_reduced']
            or book.get('build')!=BUILD or book.get('points')!=list(POINTS)
            or book.get('angles')!=plate_views.BEARINGS
            or book.get('plate_sha256')!=sha256((folder/'plate-views.json').read_bytes()).hexdigest()
            or book.get('round_sha256')!=sha256((folder/'fixed-ammo.json').read_bytes()).hexdigest()):
        raise ValueError('incompatible point policies')
    return book


@lru_cache(maxsize=256)
def _binding(root,shell):
    rows=manifest(root)['batteries'].get(signature(shell))
    if not rows:return None
    # The own range HUD can be rounded to one decimal kilometre.
    row=min(rows,key=lambda item:abs(item['max_km']-shell.range_km))
    if abs(row['max_km']-shell.range_km)>.05001:return None
    return row


@lru_cache(maxsize=16)
def _read(root,identity):
    data=manifest(root)
    info=data['hulls'][identity]
    path=Path(root)/'assets/fleet/aim-policies'/(identity[0]+'.bin')
    n,m=data['he_count'],data['sap_count']
    size=2*plate_views.BEARINGS*(4*n+16*m)
    if not (0<size<=8*1024*1024 and 0<=info['offset'] and 0<info['size']<=size):
        raise ValueError('invalid policy width')
    with path.open('rb')as stream:
        stream.seek(info['offset'])
        block=stream.read(info['size'])
    if (len(block)!=info['size'] or sha256(block).hexdigest()!=info['sha256']
            or zstd.frame_content_size(block)!=size):
        raise ValueError('unverified policy table')
    raw=zstd.ZstdDecompressor().decompress(block,max_output_size=size)
    array=np.frombuffer(raw,dtype='u1').reshape(2,-1)
    k=plate_views.BEARINGS*2*n
    he=array[:,:2*k].reshape(2,2,2,plate_views.BEARINGS,n)
    sap=array[:,2*k:].reshape(2,2,8,plate_views.BEARINGS,m)
    if n and he[:,:,0].max()>7:
        raise ValueError('invalid HE point')
    return he,sap


@lru_cache(maxsize=1024)
def _hull(root,dimensions):
    db=manifest(root)
    hull=db['targets'].get(str(dimensions.parameter_id))
    if not hull:return None
    stamp=db['hulls'][hull]['dimensions']
    if stamp!=[dimensions.length,dimensions.deck_height,dimensions.waterline_height]:
        return None
    return hull


def warm(root,dimensions):
    """One load per hull before the fast sight, including both fire modes."""
    try:
        identity=_hull(root,dimensions)
        if identity:
            _read(root,identity)
            plate_views._panels(root)
            return True
    except (OSError,ValueError,KeyError,TypeError,IndexError,zstd.ZstdError):
        pass
    return False


def lookup(root,dimensions,shell,bearing,km,previous_index,factors=FRESH,*,wide_weight=0.):
    """HE picks or paired SAP scores for the central and wider patterns."""
    if factors not in (FRESH,STRUCTURE_REDUCED):return None
    state=int(factors==STRUCTURE_REDUCED)
    try:
        binding=_binding(root,shell)
        hull=_hull(root,dimensions)
        if not binding or not hull:return None
        axis=binding['km']
        if not axis[0]<=km<=axis[-1]:return None
        he,sap=_read(root,hull)
        he,sap=he[state],sap[state]
        l=min(bisect_right(axis,km)-1,len(axis)-2)
        frac=(km-axis[l])/(axis[l+1]-axis[l])
        lo=binding['start']+l
        i=int(bearing/plate_views.STEP)
        t=bearing/plate_views.STEP-i
        left=i%plate_views.BEARINGS
        right=(i+1)%plate_views.BEARINGS
        corners=((left,lo,(1.-t)*(1.-frac)),(left,lo+1,(1.-t)*frac),
                 (right,lo,t*(1.-frac)),(right,lo+1,t*frac))
        if shell.kind=='CS':
            # Keep every point to resolve the part-specific choice, e.g.
            # a pierceable stern versus an unreachable centre belt.
            values=sum(weight*sap[:,:,a,j] for a,j,weight in corners if weight)/255.
            return None,values[0],values[1]
        # HE stores the best point and the mask of close alternatives.
        # Blend the neighbouring decisions, never the armour thickness.
        votes=[0.]*8
        retain=0.
        for distribution,strength in zip(he,(1.-wide_weight,wide_weight)):
            if not strength:continue
            for a,j,weight in corners:
                if not weight:continue
                index,mask=int(distribution[0,a,j]),int(distribution[1,a,j])
                if not mask:continue
                votes[index]+=weight*strength
                if previous_index is not None and mask&(1<<previous_index):
                    retain+=weight*strength
        if not any(votes):return None
        best=votes.index(max(votes))
        return (previous_index if retain>=.75 else best),None,None
    except (OSError,ValueError,KeyError,TypeError,IndexError,zstd.ZstdError):
        return None
