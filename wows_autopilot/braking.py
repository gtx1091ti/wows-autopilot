"""Predict a complete throttle/rudder braking sequence up to rest."""
from .control_rollout import Controls


def braking_trajectory(model,state,current,*,brake_gear=0,delay_s=0.,delay_controls=None,
                       rudder=0,rudder_hold_s=0.,maximum_seconds=90.,dt=.5,step_function=None):
    if brake_gear not in (0,-1) or not 0<=delay_s<=10 or not 0<=rudder_hold_s<=30 or not 0<dt<=1 or not 1<=maximum_seconds<=120:
        raise ValueError('bounded forward-motion braking program required')
    advance=step_function or model.advance
    elapsed=0.;next_input=.12;applied=current;s=state;trace=[];release_reverse=False
    while elapsed<maximum_seconds-1e-9:
        braking=elapsed>=delay_s
        if braking and brake_gear==-1 and s.speed_knots<=1.:release_reverse=True
        target_gear=(0 if release_reverse else brake_gear) if braking else (delay_controls or current).telegraph
        target_rudder=rudder if elapsed<delay_s+rudder_hold_s else 0
        if not braking:target_rudder=(delay_controls or current).rudder
        if braking and abs(s.speed_knots)<1:target_rudder=0
        if elapsed>=next_input-1e-9:
            if applied.telegraph!=target_gear:
                applied=Controls(applied.telegraph+(1 if target_gear>applied.telegraph else -1),applied.rudder)
            elif applied.rudder!=target_rudder:
                applied=Controls(applied.telegraph,applied.rudder+(1 if target_rudder>applied.rudder else -1))
            next_input=elapsed+.5
        tick=min(dt,maximum_seconds-elapsed,next_input-elapsed)
        for boundary in (delay_s,delay_s+rudder_hold_s):
            if elapsed<boundary<elapsed+tick:tick=boundary-elapsed
        s=advance(s,applied,tick);elapsed+=tick;trace.append((elapsed,s))
        if braking and applied==Controls(0,0) and abs(s.speed_knots)<.05 and abs(s.rudder_fraction)<.025 and abs(s.yaw_rate_deg_s)<.12:
            return {'trace':trace,'stopped':True,'brake_gear':brake_gear,'reverse_released':release_reverse,
                    'rudder':rudder,'rudder_hold_s':rudder_hold_s,'delay_s':delay_s}
    return {'trace':trace,'stopped':False,'brake_gear':brake_gear,'reverse_released':release_reverse,
            'rudder':rudder,'rudder_hold_s':rudder_hold_s,'delay_s':delay_s}
