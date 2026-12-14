"""User-agreed class/range/impact-aspect policy; no expected-damage claim."""
from math import atan2,degrees,hypot,isfinite
from .structured_target_motion import forecast_offset
from .coarse_aim_points import world_offset_to_ship

# Use one continuous screen anchor through a close pass. Switching halves
# at broadside otherwise moves the reference by 36% of the model length.
CLOSE_BATTLESHIP_KM = 4.0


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


def candidate_groups(kind,pose):
    angle=pose['aspect_degrees'];distance=pose['range_km'];end=pose['exposed_end']
    if kind=='Destroyer':return [('mid_upper_hull',)]
    if kind not in ('Battleship','Cruiser','AirCarrier','AircraftCarrier'):return []
    if kind=='Battleship' and 0<distance<=CLOSE_BATTLESHIP_KM:
        return [('waterline_belt',)]
    if angle<=45.+1e-8:
        return [('superstructure',)] if kind=='Battleship' else [(end+'_low',),('superstructure',)]
    prefix=('forward','aft') if end=='bow' else ('aft','forward')
    def band(name):
        halves=tuple(p+'_'+name for p in prefix)
        return (name,*halves) if abs(angle-90.)<1e-6 else halves
    if kind=='Battleship' and distance>16.:return [band('upper_belt'),('superstructure',)]
    return [band('waterline_belt'),band('upper_belt'),('superstructure',)]


def select_impact_region(kind,pose,selector,*,previous_part=None,switch_margin_degrees=5.,coarse_dimensions_only=False):
    if not isfinite(switch_margin_degrees) or switch_margin_degrees<0:
        raise ValueError('nonnegative region switch margin required')
    if type(coarse_dimensions_only) is not bool:
        raise ValueError('explicit boolean coarse dimension scope required')
    if coarse_dimensions_only and selector is not None:
        raise ValueError('coarse dimension policy cannot claim armor geometry')
    groups=candidate_groups(kind,pose)
    base={'method':'user_class_range_impact_pose_v1','target_kind':kind,'impact_pose':pose,
        'candidate_groups':groups,'selected_part':None,'expected_damage_modelled':False,
        'exact_citadel_location_known':False,'descent_is_scenario_assumption':True,
        'candidates':[],'weapon_release_authorized':False}
    if not groups:return dict(base,reason='unsupported_ship_kind')
    if kind=='Battleship' and groups==[('waterline_belt',)]:
        return dict(base,selected_part='waterline_belt',reason='close_battleship_stable_center',
                    coarse_dimensions_only=coarse_dimensions_only,armor_angle_checked=False)
    if coarse_dimensions_only:
        # The user's class/range/impact-aspect rule selects a coarse body
        # region. No plate normals, penetration, core bounds or hull mesh are
        # synthesized from length/deck/waterline data.
        return dict(base,selected_part=groups[0][0],reason='coarse_class_range_impact_pose_region',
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
