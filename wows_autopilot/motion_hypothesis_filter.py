"""Compare explicit ship-specific state candidates against past motion only."""
from dataclasses import replace
from math import hypot,isfinite,pi,sqrt,radians
from .enemy_propulsion import rollout
from .path_intercept import TargetPath
from .target_motion import slope
from .motion_observation import SPEED_SOURCES,predicted_observed_speed,predicted_observed_turn_rate

def assess(observations,hypotheses,*,context,target_id,ship_parameter_id,
           speed_source,speed_tolerance_knots=1.5,position_tolerance_m=25.,heading_tolerance_degrees=3.,
           propulsion_solver=None,turn_rate_tolerance_deg_s=.25):
    if speed_source not in SPEED_SOURCES:
        raise ValueError('speed must be aligned to motion observations; raw HUD speed is unsupported')
    if not 4<=len(observations)<=48 or not 1<=len(hypotheses)<=128:raise ValueError('bounded history and candidate set required')
    has_turn_rate=all('turn_rate_window' in o for o in observations)
    if any('turn_rate_window' in o for o in observations) and not has_turn_rate:
        raise ValueError('turn-rate observations must cover the whole history')
    limits=(speed_tolerance_knots,position_tolerance_m,heading_tolerance_degrees)
    if has_turn_rate:limits+=(turn_rate_tolerance_deg_s,)
    if not all(isfinite(v) and v>0 for v in limits):raise ValueError('positive observation tolerances required')
    first,last=observations[0],observations[-1];start=first['game_clock'];span=last['game_clock']-start
    if not 1<=span<=12:raise ValueError('history span must be 1..12 seconds')
    for o in observations:
        if not all(isfinite(v) for v in (o['game_clock'],o['speed_knots'],o['heading_radians'],*o['position_km'])):
            raise ValueError('finite observations required')
    if any(not 0<b['game_clock']-a['game_clock']<=2 or b['sequence']<=a['sequence'] for a,b in zip(observations,observations[1:])):
        raise ValueError('history gap or frame reversal')
    yaw_rows=[]
    for o in observations:
        yaw=o['heading_radians']
        if yaw_rows:yaw=yaw_rows[-1][1]+(yaw-yaw_rows[-1][1]+pi)%(2*pi)-pi
        yaw_rows.append((o['game_clock'],yaw))
    omega=slope([r for r in yaw_rows if r[0]>=last['game_clock']-2],1)
    diagnostics=[];compatible=[]
    for h in hypotheses:
        if (h.context,h.target_id,h.parameters_ship_id,h.source_frame)!=(context,target_id,ship_parameter_id,first['sequence']):
            raise ValueError('candidate belongs to another ship or history')
        outcome=rollout(first['position_km'],h,span,propulsion_solver=propulsion_solver);speed=TargetPath(outcome['states'])
        heading_points=[(0,h.heading_radians,0.)]
        if h.steering:
            for t,rudder,yaw_rate,heading_degrees in outcome['steering_states']:
                previous=heading_points[-1][1];heading=previous+(radians(heading_degrees)-previous+pi)%(2*pi)-pi
                heading_points.append((t,heading,0.))
        else:heading_points.append((span,h.heading_radians+h.turn_rate_rad_s*span,0.))
        heading=TargetPath(heading_points);errors=[]
        for o in observations[1:]:
            dt=o['game_clock']-start;p=outcome['path'].at(dt)
            measured_speed=predicted_observed_speed(outcome['path'],speed,lambda t:heading.at(t)[0],o,start,speed_source)
            error=(measured_speed-o['speed_knots'],hypot(p[0]-o['position_km'][0],p[1]-o['position_km'][1])*1000,
                abs((heading.at(dt)[0]-o['heading_radians']+pi)%(2*pi)-pi)*180/pi)
            if has_turn_rate:
                error+=((predicted_observed_turn_rate(lambda t:heading.at(t)[0],o,start)-o['turn_rate_rad_s'])*180/pi,)
            errors.append(error)
        rmse=tuple(sqrt(sum(e[i]**2 for e in errors)/len(errors)) for i in range(len(limits)))
        # A good average fit cannot conceal a recent maneuver. The newest
        # observation must also remain consistent with this current-state claim.
        latest=tuple(abs(v) for v in errors[-1])
        accepted=all(e<=limit for e,limit in zip(rmse,limits)) and all(e<=limit for e,limit in zip(latest,limits))
        diagnostics.append({'name':h.name,'speed_rmse_knots':rmse[0],'position_rmse_m':rmse[1],
            'heading_rmse_degrees':rmse[2],'latest_speed_error_knots':latest[0],'latest_position_error_m':latest[1],
            'latest_heading_error_degrees':latest[2],'turn_rate_rmse_deg_s':rmse[3] if has_turn_rate else None,
            'latest_turn_rate_error_deg_s':latest[3] if has_turn_rate else None,
            'compatible':accepted,'normalized_score':sum(e/limit for e,limit in zip(rmse,limits))})
        if not accepted:continue
        steering=h.steering;parameters=h.parameters;expiry=h.boost_expires_in_s;after=h.parameters_after_boost
        gear=h.commanded_gear;gear_commands=h.gear_commands
        if gear_commands:
            gear=next(g for t,g in reversed(gear_commands) if t<=span+1e-9)
            gear_commands=((0,gear),)+tuple((t-span,g) for t,g in gear_commands if t>span+1e-9)
        if steering:
            current_command=next(c for t,c in reversed(steering.rudder_commands) if t<=span+1e-9)
            commands=((0,current_command),)+tuple((t-span,c) for t,c in steering.rudder_commands if t>span+1e-9)
            steering=replace(steering,initial_rudder_fraction=outcome['steering_states'][-1][1],rudder_commands=commands)
        if expiry is not None:
            if expiry<=span:parameters=after;expiry=None;after=None
            else:expiry-=span
        # An interval-average speed is not an instantaneous engine state.
        # Retain each surviving model's endpoint speed/yaw instead of replacing
        # them with a delayed average and losing its acceleration history.
        end_state=outcome['final_propulsion_state']
        end_omega=omega
        if speed_source!='position_window_difference':end_state=replace(end_state,speed=last['speed_knots'])
        elif steering:end_omega=radians(outcome['steering_states'][-1][2])
        compatible.append(replace(h,source_frame=last['sequence'],parameters=parameters,
            state=end_state,
            heading_radians=last['heading_radians'],turn_rate_rad_s=end_omega,steering=steering,
            commanded_gear=gear,gear_commands=gear_commands,
            boost_expires_in_s=expiry,parameters_after_boost=after,
            state_source=h.state_source+'; compatible with past motion, not directly observed'))
    return {'state':'ambiguous_candidates' if len(compatible)>1 else 'single_compatible_candidate' if compatible else 'no_candidate_explains_history',
        'compatible_hypotheses':tuple(compatible),'diagnostics':sorted(diagnostics,key=lambda r:r['normalized_score']),
        'history_seconds':span,'latest_source_frame':last['sequence'],'engine_state_directly_observed':False,
        'speed_source':speed_source,
        'selected_hypothesis':None,'probability_interpretation':None,'input_sent':False,'weapon_release_authorized':False}
