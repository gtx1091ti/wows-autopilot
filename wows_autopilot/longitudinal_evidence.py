"""Causal evidence of speed change, separate from curvature and camera motion."""
from math import hypot,sin,cos,isfinite,sqrt,pi


def assess_longitudinal_change(observations,*,km_per_second_per_knot=.0026854):
    base={'state':'insufficient_history','acceleration_supported':False,
          'is_statistical_confidence':False,'input_sent':False,'weapon_release_authorized':False}
    if not observations or len(observations)>48 or not isfinite(km_per_second_per_knot) or km_per_second_per_knot<=0:
        raise ValueError('bounded history and positive game speed scale required')
    if len(observations)<10:return base
    span=observations[-1]['game_clock']-observations[0]['game_clock']
    if span<4.5:return base
    if span>12:raise ValueError('history exceeds evidence window')
    for row in observations:
        if not all(isfinite(v) for v in (row['game_clock'],row['heading_radians'],*row['position_km'])):
            raise ValueError('finite positions and headings required')
    if any(not 0<b['game_clock']-a['game_clock']<=1 or b['sequence']<=a['sequence']
           for a,b in zip(observations,observations[1:])):
        raise ValueError('history gap or frame reversal')
    travel=[0.]
    for a,b in zip(observations,observations[1:]):
        dx=b['position_km'][0]-a['position_km'][0];dz=b['position_km'][1]-a['position_km'][1]
        yaw=a['heading_radians']+((b['heading_radians']-a['heading_radians']+pi)%(2*pi)-pi)/2
        direction=1 if dx*sin(yaw)+dz*cos(yaw)>=0 else -1
        travel.append(travel[-1]+direction*hypot(dx,dz))
    # Compare straight and quadratic fits of signed distance along the path.
    # Rotating a constant-speed velocity vector is not longitudinal acceleration.
    times=[r['game_clock']-observations[-1]['game_clock'] for r in observations]
    mean_t=sum(times)/len(times);t=[v-mean_t for v in times]
    mean_y=sum(travel)/len(travel);y=[v-mean_y for v in travel]
    mean_square=sum(v*v for v in t)/len(t);q=[v*v-mean_square for v in t]
    aa=sum(v*v for v in t);ab=sum(a*b for a,b in zip(t,q));bb=sum(v*v for v in q)
    ay=sum(a*b for a,b in zip(t,y));by=sum(a*b for a,b in zip(q,y));det=aa*bb-ab*ab
    if det<=1e-12:return base
    linear=ay/aa;slope=(ay*bb-by*ab)/det;quadratic=(by*aa-ay*ab)/det
    error_linear=sum((value-linear*stamp)**2 for value,stamp in zip(y,t))
    error_curve=sum((value-slope*stamp-quadratic*square)**2 for value,stamp,square in zip(y,t,q))
    acceleration=2*quadratic/km_per_second_per_knot
    current_speed=(slope+2*quadratic*t[-1])/km_per_second_per_knot
    # Correlated/interpolated positions violate independent-sample assumptions.
    # Inflate the residual-based scale and label this a conservative heuristic,
    # not a calibrated p-value or a confidence interval.
    error_scale=2*sqrt(max(0,error_curve)/(len(t)-3)*aa/det*3)/km_per_second_per_knot
    improvement=1-error_curve/error_linear if error_linear>1e-12 else 0.
    supported=(improvement>=.35 and abs(acceleration)*span>=1.5 and
               abs(acceleration)>=max(.2,3*error_scale))
    state=('speeding_up' if current_speed*acceleration>0 else 'slowing_down') if supported else 'no_resolved_speed_change'
    return dict(base,state=state,acceleration_supported=supported,history_seconds=span,
        observed_at=observations[-1]['game_clock'],source_frame=observations[-1]['sequence'],
        longitudinal_acceleration_knots_s=acceleration,fitted_endpoint_speed_knots=current_speed,
        residual_scale_knots_s=error_scale,quadratic_improvement_fraction=improvement,
        linear_residual_rmse_m=sqrt(error_linear/len(t))*1000,quadratic_residual_rmse_m=sqrt(error_curve/len(t))*1000,
        limitations=['Evidence of speed change does not identify throttle versus rudder drag.',
                     'A quadratic history fit is not used as unbounded future acceleration.',
                     'Thresholds are engineering heuristics pending broader live validation.'])
