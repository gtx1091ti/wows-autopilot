"""WP8 escape maneuver set (C1): turning-only escapes, model-computed length.

User rule (2026-12-07): escapes are turns only -- full rudder holding speed, or full rudder
while reducing to half speed (the model's tightest turn). Stop and reverse only for
low-speed close quarters, so a stop counts as an escape only at or below gear-1 speed.

An escape is complete when the heading has changed by TURN_COMPLETE_DEG (a turn-away past
perpendicular; 180 deg is unreachable at gear 1-2 within the 60 s validated envelope),
not after a fixed 30 s. Its full length must keep clearance >= 0 including the
trajectory error envelope, which is validated up to ESCAPE_HORIZON_S.
"""
from math import isfinite
from .control_rollout import Controls,rollout

ESCAPE_HORIZON_S=60.
TURN_COMPLETE_DEG=120.
STOP_ESCAPE_MAX_KNOTS=9.5
HALF_GEAR=2


def maneuvers(gear,speed_knots):
    """Escape programs available at a forward gear: (kind, controls)."""
    out=[]
    if gear>0:
        for g in dict.fromkeys((gear,min(gear,HALF_GEAR))):
            for r in (-2,2):out.append(('turn',Controls(g,r)))
    if abs(speed_knots)<=STOP_ESCAPE_MAX_KNOTS:out.append(('stop',Controls(0,0)))
    return out


def _turn_complete(trace,start_heading):
    total=0.;previous=start_heading
    for index,(elapsed,s) in enumerate(trace):
        step=((s.heading_deg-previous+180)%360)-180;total+=step;previous=s.heading_deg
        if abs(total)>=TURN_COMPLETE_DEG:return index
    return None


def _stopped(trace):
    for index,(elapsed,s) in enumerate(trace):
        if abs(s.speed_knots)<.5:return index
    return None


def check_escape(model,state,current,clearance_at,*,elapsed_offset=0.,transition=None,input_delay=.12,gear=None):
    """Return the best complete escape from `state` (or None) and all evaluated options.

    clearance_at(total_elapsed_s, state) -> km clearance including uncertainty; -inf when
    the uncertainty model does not cover the state.
    """
    gear=current.telegraph if gear is None else gear
    horizon=ESCAPE_HORIZON_S-elapsed_offset
    options=[]
    if horizon<=1:return None,options
    step=transition or model.advance
    for kind,controls in maneuvers(gear,state.speed_knots):
        trace=rollout(state,[(controls,horizon)],model.parameters,dt=.5,initial_controls=current,feedback_period=.5,
                      step_function=step,initial_input_delay=input_delay)
        end=_turn_complete(trace,state.heading_deg) if kind=='turn' else _stopped(trace)
        option={'kind':kind,'telegraph':controls.telegraph,'rudder':controls.rudder,'complete':end is not None,
                'duration_s':None if end is None else trace[end][0],'min_clearance_km':float('inf')}
        # Incomplete maneuvers are still scored over their whole trace for the emergency choice.
        for elapsed,s in (trace[:end+1] if end is not None else trace):
            c=clearance_at(elapsed_offset+elapsed,s)
            option['min_clearance_km']=min(option['min_clearance_km'],c)
            if not isfinite(c) or c<0:break
        option['feasible']=option['complete'] and isfinite(option['min_clearance_km']) and option['min_clearance_km']>=0
        options.append(option)
    feasible=[o for o in options if o['feasible']]
    best=max(feasible,key=lambda o:(o['kind']=='turn',o['min_clearance_km'])) if feasible else None
    return best,options


def least_bad_escape(options):
    """Emergency choice when no complete escape exists: the most clearance kept, turns first."""
    if not options:return None
    return max(options,key=lambda o:(o['min_clearance_km'] if isfinite(o['min_clearance_km']) else -1e9,o['kind']=='turn'))
