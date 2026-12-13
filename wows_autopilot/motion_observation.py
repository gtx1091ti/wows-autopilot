"""Compare a motion model to the actual time interval of a speed observation."""
from math import hypot,sin,cos,isfinite,pi

SPEED_SOURCES=('position_difference','position_window_difference','verified_aligned_velocity','synthetic')


def predicted_observed_speed(position_path,speed_path,heading_at,row,epoch,speed_source):
    t=row['game_clock']-epoch
    if speed_source!='position_window_difference':
        return speed_path.at(t)[0]
    window=row.get('speed_window')
    if not isinstance(window,dict):raise ValueError('windowed speed needs its measurement interval')
    start=window['start_game_clock'];end=row['game_clock'];scale=window['km_per_second_per_knot']
    prior=window['start_position_km']
    if len(prior)!=2 or not all(isfinite(v) for v in (start,end,scale,*prior)) or not .1<=end-start<=3 or scale<=0:
        raise ValueError('invalid speed measurement interval')
    # If the measurement begins before this rollout, the already observed
    # prefix is a boundary condition, not an extrapolation into the past.
    a=position_path.at(start-epoch) if start>=epoch else prior
    b=position_path.at(t);dx,dz=b[0]-a[0],b[1]-a[1];heading=heading_at(t)
    sign=1 if dx*sin(heading)+dz*cos(heading)>=0 else -1
    return sign*hypot(dx,dz)/(end-start)/scale


def predicted_observed_turn_rate(heading_at,row,epoch):
    window=row['turn_rate_window'];start=window['start_game_clock'];end=row['game_clock']
    prior=window['start_heading_radians']
    if not all(isfinite(v) for v in (start,end,prior,row['turn_rate_rad_s'])) or not .1<=end-start<=3:
        raise ValueError('invalid turn-rate observation interval')
    a=heading_at(start-epoch) if start>=epoch else prior
    b=heading_at(end-epoch)
    return ((b-a+pi)%(2*pi)-pi)/(end-start)
