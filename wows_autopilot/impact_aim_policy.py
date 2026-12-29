"""User-agreed class/range/impact-aspect policy; no expected-damage claim."""
from bisect import bisect_right
from functools import lru_cache
import json
from math import atan2,degrees,hypot,isfinite,sin,cos,radians
from pathlib import Path
from .structured_target_motion import forecast_offset
from .coarse_aim_points import world_offset_to_ship


def impact_pose(state,origin_km,flight_time,*,final=False):
    if len(origin_km)!=2 or not all(isfinite(v) for v in (*origin_km,flight_time)) or not .1<=flight_time<=15:
        raise ValueError('finite firing origin and flight time required')
    dx,dz=forecast_offset(state,flight_time,final=final)
    center=(state['position_km'][0]+dx,state['position_km'][1]+dz)
    heading=state['heading_radians']+state['turn_rate_rad_s']*flight_time
    toward=world_offset_to_ship((origin_km[0]-center[0],0.,origin_km[1]-center[1]),heading)
    distance=hypot(toward[0],toward[2])
    if distance<1e-6:raise ValueError('firing origin intersects target center')
    aspect=degrees(atan2(abs(toward[0]),abs(toward[2])))
    return {'target_center_km':center,'heading_radians':heading,'range_km':distance,
        'aspect_degrees':aspect,'exposed_end':'bow' if toward[2]>=0 else 'stern',
        'incoming_local_xz':(-toward[0],-toward[2]),'flight_time_s':flight_time,
        'pose_epoch':'expected_impact','origin_epoch':'firing_observation','final_acceleration_model':final}


def candidate_groups(kind,pose,ammo_type='AP'):
    angle=pose['aspect_degrees'];distance=pose['range_km'];end=pose['exposed_end']
    if kind=='Destroyer':return [('mid_upper_hull',)]
    if kind not in ('Battleship','Cruiser','AirCarrier','AircraftCarrier'):return []
    if ammo_type=='HE':
        return [('superstructure',)] if kind=='Battleship' else [('mid_upper_hull',)]
    if angle<=45.+1e-8:
        if kind!='Battleship':return [(end+'_low',),('superstructure',)]
        groups=[('superstructure',)]
        # The ship centre and the existing on-screen anchor can cross the
        # angle boundary at different times. Keep the nearer half eligible
        # only while its own local aspect is still side-on.
        offset=pose.get('half_anchor_km',0.)
        if 0<offset<distance<=16.:
            lateral=distance*sin(radians(angle))
            longitudinal=distance*cos(radians(angle))
            if lateral>abs(longitudinal-offset):
                groups.append((('forward' if end=='bow' else 'aft')+'_waterline_belt',))
        return groups
    prefix=('forward','aft') if end=='bow' else ('aft','forward')
    def band(name):
        halves=tuple(p+'_'+name for p in prefix)
        return (name,*halves) if abs(angle-90.)<1e-6 else halves
    if kind=='Battleship' and distance>16.:return [band('upper_belt'),('superstructure',)]
    return [band('waterline_belt'),band('upper_belt'),('superstructure',)]


_HE_BEARINGS=(0,5,*range(10,171,10),175,180)


@lru_cache(maxsize=1)
def _he_tables():
    # The lookup is optional on older installations. A missing or unbound
    # profile must never displace the geometric anchor.
    try:
        path=Path(__file__).resolve().parents[1]/'assets/fleet/cruiser-he.json'
        data=json.loads(path.read_bytes())
        if (data['schema']==1 and data['kind']=='Battleship' and
                data['build']=='13699633' and data['ranges']==[2,3,4,5,6,8,10] and
                data['angles']==list(_HE_BEARINGS) and data['lift_m']==3 and
                data['levels']==[0,.25,.5,.75,1] and isinstance(data['tables'],dict)):
            return data
    except (OSError,KeyError,TypeError,ValueError):
        pass
    return {}


@lru_cache(maxsize=2048)
def _he_grid(ammo_id,parameter_id,fit='standard'):
    data=_he_tables()
    if not data:return None
    tables=data['tables'] if fit=='standard' else data.get('loadouts',{}).get(fit,{})
    profiles=tables.get(str(ammo_id))
    grid=profiles.get(str(parameter_id)) if isinstance(profiles,dict) else None
    count=len(data['angles'])
    if (not isinstance(grid,str) or len(grid)!=count*len(data['ranges']) or
            set(grid)-set('01234') or grid[-count:]!='0'*count):
        return None
    # Temper a narrow optimum, without extending a correction into an
    # adjacent pose with no gain. Then interpolate in both physical axes.
    rows=[]
    for i in range(0,len(grid),count):
        v=[data['levels'][int(x)] for x in grid[i:i+count]]
        rows.append(tuple(min(x,(2*x+v[max(0,j-1)]+v[min(count-1,j+1)])/4)
                          for j,x in enumerate(v)))
    return data['ranges'],rows


def _he_adjustment(ammo_id,parameter_id,distance,angle,fit='standard'):
    if distance>=10 or type(ammo_id) is not int or type(parameter_id) is not int:return 0.
    grid=_he_grid(ammo_id,parameter_id,fit)
    if grid is None:return 0.
    distances,rows=grid
    i=max(0,bisect_right(distances,distance)-1)
    j=min(bisect_right(_HE_BEARINGS,angle)-1,len(rows[0])-2)
    u=(angle-_HE_BEARINGS[j])/(_HE_BEARINGS[j+1]-_HE_BEARINGS[j])
    a=rows[i][j]*(1-u)+rows[i][j+1]*u
    b=rows[i+1][j]*(1-u)+rows[i+1][j+1]*u
    return a+(b-a)*max(0.,(distance-distances[i])/(distances[i+1]-distances[i]))


def cruiser_he_region(kind,pose,dimensions,*,ammo_id=None,build=None,fit='standard'):
    """A continuous surface HE anchor. Range and aspect are at predicted impact.

    Side-on, put the centre of dispersion high in the freeboard. End-on, a
    close exposed end is large enough to shoot; at range the deck/superstructure
    junction offers more margin. These are geometry estimates, not a plate map.
    """
    if kind not in ('Battleship','Cruiser','AirCarrier','AircraftCarrier'):return None
    aspect=pose['aspect_degrees']
    distance=pose['range_km']
    end=pose['exposed_end']
    if not 0<=aspect<=90 or not isfinite(distance) or distance<=0 or end not in ('bow','stern'):
        raise ValueError('invalid HE impact pose')
    def blend(x,start,stop):
        t=min(1.,max(0.,(x-start)/(stop-start)))
        return t*t*(3.-2.*t)
    end_on=1.-blend(aspect,12.,55.)
    at_range=blend(distance,5.,13.)
    end_weight=end_on*(1.-at_range)
    longitudinal=(1 if end=='bow' else -1)*.26*dimensions.length*end_weight
    freeboard=dimensions.deck_height-dimensions.waterline_height
    # Keep the reference well above the waterline. The endpoint weights
    # change smoothly even across 45 degrees and a bow/stern sign change.
    high=.82+.06*at_range+.20*end_on*at_range
    height=dimensions.waterline_height+freeboard*(high-.04*end_weight)
    correction=0.
    if kind=='Battleship' and build=='13699633':
        correction=_he_adjustment(ammo_id,dimensions.parameter_id,distance,
                                    aspect if end=='bow' else 180.-aspect,fit)
        height+=correction*(dimensions.deck_height+3.-height)
        longitudinal*=1.-correction
    part=(end if end_weight*(1.-correction)>=.5 else
          'upper_belt' if end_on<.5 and correction<.5 else 'mid_upper_hull')
    allowed=['upper_belt','mid_upper_hull']
    if end_weight>0:allowed.append(end)
    return dict(method='secondary_cruiser_he',target_kind=kind,impact_pose=pose,selected_part=part,
                candidate_groups=[tuple(allowed)],anchor_m=(0.,height,longitudinal),
                he_first_contact_weight=correction,he_loadout=fit,
                coarse_dimensions_only=not correction,armor_angle_checked=False,expected_damage_modelled=False,
                weapon_release_authorized=False)


def select_impact_region(kind,pose,selector,*,previous_part=None,switch_margin_degrees=5.,coarse_dimensions_only=False,ammo_type='AP'):
    if not isfinite(switch_margin_degrees) or switch_margin_degrees<0:
        raise ValueError('nonnegative region switch margin required')
    if type(coarse_dimensions_only) is not bool:
        raise ValueError('explicit boolean coarse dimension scope required')
    if coarse_dimensions_only and selector is not None:
        raise ValueError('coarse dimension policy cannot claim armor geometry')
    groups=candidate_groups(kind,pose,ammo_type)
    base={'method':'user_class_range_impact_pose_v1','target_kind':kind,'impact_pose':pose,
        'candidate_groups':groups,'selected_part':None,'expected_damage_modelled':False,
        'exact_citadel_location_known':False,'descent_is_scenario_assumption':True,
        'candidates':[],'weapon_release_authorized':False}
    if not groups:return dict(base,reason='unsupported_ship_kind')
    if coarse_dimensions_only:
        # The user's class/range/impact-aspect rule selects a coarse body
        # region. No plate normals, penetration, core bounds or hull mesh are
        # synthesized from length/deck/waterline data.
        part=groups[0][0]
        reason='coarse_class_range_impact_pose_region'
        if kind=='Battleship' and pose.get('half_anchor_km',0.)>0:
            # Do not make a full screen traverse for a bow/stern label flip.
            # No preservation across an incompatible range or hull region.
            angle=radians(pose['aspect_degrees'])
            along=pose['range_km']*cos(angle)
            bands=('forward_waterline_belt','aft_waterline_belt','forward_upper_belt','aft_upper_belt')
            valid_groups=groups if pose['aspect_degrees']<=45. else groups[:1]
            if previous_part in bands and any(previous_part in g for g in valid_groups):
                near=previous_part.startswith('forward')==(pose['exposed_end']=='bow')
                offset=pose['half_anchor_km']*(1 if near else -1)
                if pose['range_km']*sin(angle)>abs(along-offset):
                    part=previous_part
                    reason='retained_projected_half'
        return dict(base,selected_part=part,reason=reason,
            coarse_dimensions_only=True,armor_angle_checked=False,armor_mesh_available=False,
            armor_angle_check_available=False,descent_is_scenario_assumption=False,
            selection_basis='ship class, predicted impact aspect/range, coarse hull dimensions',
            hull_region_accuracy='approximate; equipped hull and exact armor/citadel unresolved')
    if kind=='Destroyer':return dict(base,selected_part='mid_upper_hull',reason='destroyer_mid_upper_always')
    if kind=='Battleship' and pose['aspect_degrees']<=45.+1e-8:
        return dict(base,selected_part='superstructure',reason='battleship_end_on_upper_structure')
    if selector is None:return dict(base,reason='armor_check_unavailable')
    base['hull_source_sha256']=selector.source_hash
    for index,parts in enumerate(groups):
        reports=selector.evaluate(pose['incoming_local_xz'],parts)
        candidates=[]
        for r in reports:
            angles=[c['impact_angle_from_normal_degrees'] for s in r['scenarios'] for c in s['contacts']
                    if 'impact_angle_from_normal_degrees' in c]
            candidates.append({'part':r['part'],'clear_angle_scenarios':r['clear_angle_scenarios'],
                'unknown_scenarios':r['unknown_scenarios'],'auto_ricochet_scenarios':r['auto_ricochet_scenarios'],
                'mean_contact_angle_degrees':sum(angles)/len(angles) if angles else None,'priority_group':index})
        base['candidates'].extend(candidates)
        eligible=[r for r in candidates if r['clear_angle_scenarios']>0]
        if eligible:
            best=min(eligible,key=lambda r:(-r['clear_angle_scenarios'],r['unknown_scenarios'],r['auto_ricochet_scenarios'],
                r['mean_contact_angle_degrees'] if r['mean_contact_angle_degrees'] is not None else 90.,parts.index(r['part'])))
            previous=next((r for r in eligible if r['part']==previous_part),None)
            grade=lambda r:(r['clear_angle_scenarios'],r['unknown_scenarios'],r['auto_ricochet_scenarios'])
            if previous is not None and previous['part']!=best['part'] and grade(previous)==grade(best):
                old_angle,new_angle=previous['mean_contact_angle_degrees'],best['mean_contact_angle_degrees']
                advantage=old_angle-new_angle if old_angle is not None and new_angle is not None else None
                if advantage is None or advantage<=switch_margin_degrees:
                    return dict(base,selected_part=previous['part'],reason='held_region_with_equivalent_angle_support',
                        challenger_part=best['part'],challenger_angle_advantage_degrees=advantage,
                        switch_margin_degrees=switch_margin_degrees)
            return dict(base,selected_part=best['part'],reason='preferred_region_with_angle_support' if index==0 else 'armor_angle_fallback')
    return dict(base,reason='no_angle_supported_region')
