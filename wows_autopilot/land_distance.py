"""Offline signed distance to alpha-pixel shoreline edges, in map kilometres."""
from .client_data import profile as client_profile
import math
import hashlib
import json
from functools import lru_cache
from pathlib import Path

import numpy as np
from scipy.ndimage import distance_transform_edt,map_coordinates


class LandDistance:
    def __init__(self,mask,rectangle,width,height,*,maximum_spacing_km=.05):
        mask=np.asarray(mask,dtype=bool)
        if mask.ndim!=2 or not all(math.isfinite(v) and v>0 for v in (width,height,maximum_spacing_km)):
            raise ValueError('finite metric rectangle and two-dimensional mask required')
        rows,cols=mask.shape
        if not rows or not cols or not mask.any() or mask.all():
            raise ValueError('shoreline requires both land and water')
        self.x0=(rectangle['x']-.5)*width;self.n0=(.5-rectangle['y'])*height
        self.width=width;self.height=height
        px=width*rectangle['width']/cols;py=height*rectangle['height']/rows
        if not (px>0 and py>0 and rectangle['x']<=0 and rectangle['y']<=0 and
                rectangle['x']+rectangle['width']>=1 and rectangle['y']+rectangle['height']>=1):
            raise ValueError('minimap must cover the full playable area')
        factor=max(2,math.ceil(max(px,py)/maximum_spacing_km))
        self.dx=px/factor;self.dn=py/factor;self.native_spacing=(px,py)
        # Rasterize exposed faces only. On this aligned lattice the perpendicular
        # projection onto an axis-aligned pixel edge is also a lattice point.
        boundary=np.zeros((rows*factor+1,cols*factor+1),dtype=bool)
        y,x=np.nonzero(mask[:-1]!=mask[1:])
        for offset in range(factor+1):boundary[(y+1)*factor,x*factor+offset]=True
        y,x=np.nonzero(mask[:,:-1]!=mask[:,1:])
        for offset in range(factor+1):boundary[y*factor+offset,(x+1)*factor]=True
        distances=distance_transform_edt(~boundary,sampling=(self.dn,self.dx)).astype(np.float32)
        inside=mask[np.minimum(np.arange(distances.shape[0])//factor,rows-1)[:,None],
                    np.minimum(np.arange(distances.shape[1])//factor,cols-1)]
        distances[inside]*=-1
        self.field=distances

    def at(self,x,n):
        if not(-self.width/2<=x<=self.width/2 and -self.height/2<=n<=self.height/2):
            raise ValueError('position outside playable map')
        return float(map_coordinates(self.field,[[(self.n0-n)/self.dn],[(x-self.x0)/self.dx]],
                                     order=1,mode='nearest',prefilter=False)[0])

    def tips(self,x,n,heading,half_length_km=.28205):
        a=math.radians(heading)
        return {label:self.at(x+d*math.sin(a),n+d*math.cos(a)) for label,d in [('bow',half_length_km),('stern',-half_length_km)]}


def field_cache_path(root,visual,width,height):
    image=(visual.get('asset') or {}).get('minimap') or {}
    rect=visual.get('drawRect') or {}
    if not image.get('sha256') or not rect.get('available') or not width or not height:return None
    binding=[image['sha256'],*[rect[k] for k in ('x','y','width','height')],round(width,3),round(height,3)]
    key=hashlib.sha256(json.dumps(binding,separators=(',',':')).encode()).hexdigest()
    return Path(root)/'output/map-distance-fields'/(key+'.npz')


def cache_field(path,field):
    path.parent.mkdir(parents=True,exist_ok=True)
    np.savez_compressed(path,field=field.field,x0=field.x0,n0=field.n0,dx=field.dx,dn=field.dn,
                        width=field.width,height=field.height)


@lru_cache(maxsize=2)
def read_cached_field(path):
    with np.load(path,allow_pickle=False) as data:
        field=LandDistance.__new__(LandDistance)
        field.field=data['field']
        for k in ('x0','n0','dx','dn','width','height'):setattr(field,k,float(data[k]))
    return field


@lru_cache(maxsize=2)
def hull_lengths(path,build):
    catalog=json.loads(path.read_bytes())
    if catalog['build']!=build:return {}
    lengths={}
    for key,facts in catalog['ships'].items():
        variants={v.get('length_m') for v in facts.get('hull_variants',[])}
        if len(variants)==1 and facts.get('build')==build and str(facts.get('parameter_id'))==key:
            length=variants.pop()
            if type(length) in (int,float) and math.isfinite(length) and length>0:lengths[key]=length
    return lengths


def extrapolated_tips(field,width,height,heading,track,clock,*,half_length_km=.28205):
    if len(track)<3:return None
    first,middle,last=track[-3],track[-2],track[-1]
    if last['at']!=clock or not (0<middle['at']-first['at']<=1 and 0<clock-middle['at']<=1):return None
    scale=.12/(clock-first['at'])
    x=(last['x']-.5+scale*(last['x']-first['x']))*width
    n=(.5-last['y']-scale*(last['y']-first['y']))*height
    try:return field.tips(x,n,heading,half_length_km)
    except ValueError:return None


def passive_field_observation(root,visual,world,own,validation,*,track=(),build=None):
    result=dict(bow_km=None,stern_km=None,field_would_allow=None,evaluated_execution_candidates=0,
                diagnostic_buffer_km=.300,control_authority=False)
    width,height=world.map_width_km,world.map_height_km
    root=client_profile.data_root(root)
    path=field_cache_path(root,visual,width,height)
    if path is None or not path.is_file():return dict(result,state='field_unavailable')
    field=read_cached_field(path)
    if not own.map_xy or own.heading_degrees is None:return dict(result,state='pose_unavailable')
    unit=getattr(world,'native_unit_km',None)
    if not build or not unit or not math.isfinite(unit) or unit<=0:return dict(result,state='scale_unavailable')
    length=hull_lengths(Path(root)/'output/live-expanded-ship-catalog.json',build).get(str(own.parameter_id))
    if length is None:return dict(result,state='hull_length_unavailable')
    half=length*unit/30  # length/2, at 1 native unit per 15 resource metres
    result.update(ship_parameter_id=own.parameter_id,hull_length_m=length,tip_offset_km=half)
    from .world_state import own_navigation_position
    east,north,_=own_navigation_position(world,own,width,height)
    x=east-width/2;n=north-height/2
    tips=field.tips(x,n,own.heading_degrees,half)
    result.update(bow_km=tips['bow'],stern_km=tips['stern'],state='measured',field_id=path.stem)
    if own.alive:
        adjusted=extrapolated_tips(field,width,height,own.heading_degrees,track,world.game_clock,half_length_km=half)
        if adjusted is not None:result.update(extrapolated_bow_km=adjusted['bow'],extrapolated_stern_km=adjusted['stern'],extrapolation_s=.12)
    if validation.get('source_sequence')!=world.sequence or not validation.get('trajectories'):return result
    result.update(field_would_allow=0,evaluated_execution_candidates=1)
    if {h['kind'] for h in validation.get('hazards',[])}!={'public_obstacle'}:return result
    # Diagnostic at the recorded rollout poses; no substitution in the guard.
    minimum=math.inf
    for b in validation['trajectories']:
        for p in b['points']:
            ends=field.tips(p['x']-width/2,p['north']-height/2,p['heading_degrees'],half)
            minimum=min(minimum,*ends.values())
    result['projected_minimum_tip_km']=minimum
    result['field_would_allow']=int(minimum>=result['diagnostic_buffer_km'])
    return result
