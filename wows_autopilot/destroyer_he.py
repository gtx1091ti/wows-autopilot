"""Small-calibre HE aim on the target's projected midsection, in physical metres."""
from bisect import bisect_right
from functools import lru_cache
import json
from math import isfinite

from .fleet_weapons import BUILD,ROOT

DISTANCES=(2,4,6,8,10,12,14,16)
BEARINGS=tuple(range(0,181,15))
LEVELS=7
BASE=3


def heights(kind,deck):
    # Avoid narrow end plates and the waterline. Destroyer hulls generally
    # leave more hittable area than their sparse upper works.
    low,high=(.45*deck,.95*deck) if kind=='Destroyer' else (.80*deck,deck+4.8)
    return tuple(low+(high-low)*i/(LEVELS-1) for i in range(LEVELS))


@lru_cache(maxsize=1)
def profiles():
    from .fleet_motion import catalogue
    try:
        db=json.loads((ROOT/'assets/fleet/destroyer-he.json').read_bytes())
        if (db['schema']==2 and db['build']==BUILD and db['source_sha256']==catalogue()['source_sha256']
                and db['ranges']==list(DISTANCES) and db['angles']==list(BEARINGS)
                and db['levels']==LEVELS):
            return db['batteries']
    except (OSError,KeyError,TypeError,ValueError):
        pass
    return {}


def _interval(coord,axis):
    i=max(0,min(len(axis)-2,bisect_right(axis,coord)-1))
    return i,min(1.,max(0.,(coord-axis[i])/(axis[i+1]-axis[i])))


def region(kind,pose,dimensions,*,ammo_id,fit,build,battery_parameter=None):
    if kind not in ('Battleship','Cruiser','AirCarrier','AircraftCarrier','Destroyer'):
        return None
    angle=pose['aspect_degrees']
    distance=pose['range_km']
    end=pose['exposed_end']
    if not 0<=angle<=90 or not isfinite(distance) or distance<=0 or end not in ('bow','stern'):
        raise ValueError('invalid destroyer HE impact pose')
    plate=profiles().get(f'{battery_parameter}:{ammo_id}') if build==BUILD else None
    grid=(plate or {}).get('fits',{}).get(fit,{}).get(str(dimensions.parameter_id))
    level=BASE
    measured=(isinstance(grid,str) and len(grid)==len(DISTANCES)*len(BEARINGS)
              and not set(grid)-set('0123456') and distance<=DISTANCES[-1])
    if measured:
        i,u=_interval(distance,DISTANCES)
        j,v=_interval(angle if end=='bow' else 180.-angle,BEARINGS)
        def at(k):
            n=k*len(BEARINGS)+j
            return (1.-v)*int(grid[n])+v*int(grid[n+1])
        level=(1.-u)*at(i)+u*at(i+1)
    baseline=dimensions.waterline_height
    deck=dimensions.deck_height-baseline
    limits=heights(kind,deck)
    y=baseline+limits[0]+level*(limits[-1]-limits[0])/(LEVELS-1)
    part='mid_upper_hull' if kind=='Destroyer' else 'superstructure'
    return dict(method='destroyer_he',target_kind=kind,impact_pose=pose,selected_part=part,
                candidate_groups=[(part,)],anchor_m=(0.,y,0.),he_loadout=fit,
                base_penetration_mm=(plate or {}).get('penetration_mm'),coarse_dimensions_only=not measured,
                armor_angle_checked=False,expected_damage_modelled=False,weapon_release_authorized=False)
