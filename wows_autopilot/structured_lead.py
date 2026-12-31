"""Target-relative lead decisions; no camera input or weapon release authority."""
from math import isfinite
from .coarse_aim_points import world_region_anchor,ship_offset_to_world,AIM_PARTS
from .structured_target_motion import forecast_offset,forecast_heading


def relative_lead(state,dimensions,flight_time,*,native_unit_km,final=False,aim_part='upper_belt',anchor_m=None):
    if not isfinite(flight_time) or not .1<=flight_time<=15 or not 0<native_unit_km<=1:
        raise ValueError('valid flight time and world scale required')
    if aim_part not in AIM_PARTS:raise ValueError('known body reference required')
    dx,dz=forecast_offset(state,flight_time,final=final)
    heading=forecast_heading(state,flight_time)
    if anchor_m is None:
        point=world_region_anchor(dimensions,(dx/native_unit_km,0.,dz/native_unit_km),heading,1/15,aim_part)
    else:
        x,y,z=ship_offset_to_world(tuple(v/15 for v in anchor_m),heading)
        point=(dx/native_unit_km+x,y,dz/native_unit_km+z)
    return {'target_id':state['target_id'],'context':state['context'],'observed_at':state['observed_at'],
        'flight_time_s':flight_time,'offset_native_world':point,'final':final,'aim_part':aim_part,
        'aim_height_m':point[1]*15,  # region anchor height above the target waterline (scale 1/15 above)
        'source':('continuous visible hull motion' if state.get('model_kind')=='contact_trajectory' else
                  'endpoint velocity and constant turn'+('; resolved net-acceleration relaxation' if final else '')),
        'contact_generation':state.get('contact_generation'),
        'waiting_travel_added':False,'actual_controls_known':False,'weapon_release_authorized':False}


def place_relative_lead(measurement,lead,now):
    if measurement['target_ui_id']!=lead['target_id'] or not 0<=now-lead['observed_at']<=1.2:
        raise ValueError('relative aim target changed or decision expired')
    if not 0<=now-measurement['observed_game_clock']<=.15:raise ValueError('position measurement expired')
    return tuple(measurement['position_native'][i]+lead['offset_native_world'][i] for i in range(3))
