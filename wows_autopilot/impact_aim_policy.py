"""User-agreed class/range/impact-aspect policy; no expected-damage claim."""
from math import atan2,degrees,hypot,isfinite,sin,cos,radians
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


def cruiser_he_region(kind,pose,dimensions):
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
    part=end if end_weight>=.5 else 'upper_belt' if end_on<.5 else 'mid_upper_hull'
    allowed=['upper_belt','mid_upper_hull']
    if end_weight>0:allowed.append(end)
    return dict(method='secondary_cruiser_he',target_kind=kind,impact_pose=pose,selected_part=part,
                candidate_groups=[tuple(allowed)],anchor_m=(0.,height,longitudinal),
                coarse_dimensions_only=True,armor_angle_checked=False,expected_damage_modelled=False,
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
