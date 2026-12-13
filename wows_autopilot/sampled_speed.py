"""Causal low-speed estimate from the game's own native position samples."""
from math import sin,cos,radians,isfinite,sqrt


def trace_rows(packet):
    if not isinstance(packet,dict) or packet.get('clock')!='game_seconds' or packet.get('errors'):
        return ()
    rows=packet.get('rows')
    if not isinstance(rows,(tuple,list)) or not 10<=len(rows)<=128:
        return ()
    if any(not isinstance(row,(tuple,list)) or len(row)!=3 or
           any(type(v) not in (float,int) or not isfinite(v) for v in row) for row in rows):
        return ()
    return tuple(map(tuple,rows))


def estimate(rows,stamp,unit,heading,scale):
    if (not rows or not unit or unit<=0 or scale<=0 or not 0<=stamp-rows[-1][0]<=.05 or
            any(a[0]>=b[0] for a,b in zip(rows,rows[1:]))):
        return None
    recent=[r for r in rows if r[0]>=stamp-.42]
    if len(recent)<10 or recent[-1][0]-recent[0][0]<.25:
        return None
    east,north=sin(radians(heading)),cos(radians(heading))
    samples=[]
    for (t,x,z),(u,y,w) in zip(recent,recent[1:]):
        dt=u-t
        if dt>.08 or dt<.001:
            return None
        samples.append(((t+u)*.5-stamp,((y-x)*east+(w-z)*north)*unit/(dt*scale)))
    count=len(samples)
    mt=sum(t for t,v in samples)/count
    mv=sum(v for t,v in samples)/count
    slope=sum((t-mt)*(v-mv) for t,v in samples)/sum((t-mt)**2 for t,v in samples)
    endpoint=mv-mt*slope
    residual=sqrt(sum((v-endpoint-slope*t)**2 for t,v in samples)/count)
    return (endpoint,residual) if isfinite(endpoint) and isfinite(residual) else None


def blend_speed(state,controls,measurement,params):
    """Do not feed this short-term correction into the hidden propulsion history."""
    if not measurement or state.obstructed or controls.telegraph<=0 or state.speed_knots<0:
        return state.speed_knots
    maximum=params.propulsion.max_forward if params.propulsion else params.equilibrium_knots[-1]
    fast,noise=measurement
    if (not 0<fast<maximum*.5 or noise>.3 or not isfinite(noise) or
            abs(fast-state.speed_knots)>maximum*.1):
        return state.speed_knots
    # Above quarter speed smoothly return to the less noisy five-point fit.
    gain=max(0.,min(1.,2-4*max(state.speed_knots,fast)/maximum))
    return state.speed_knots+gain*(fast-state.speed_knots)


def spool_adjustment(state,controls,measurement,params,dt):
    """One observed actuator interval, bounded by remaining spool headroom.

    This counterfactual applies to a forecast only. A gear reversal, a gap or
    cruise state invalidates the inference that forward power is still rising.
    """
    p=params.propulsion
    if (not measurement or p is None or not .3<=dt<=.75 or state.obstructed
            or state.engine_downshift or state.engine_cruising or controls.telegraph<=0
            or state.engine_previous_gear!=controls.telegraph or not state.engine_power
            or not 0<state.engine_power<p.power_forward):
        return 0.
    speed,noise=measurement
    limit=p.max_forward*min(.6,controls.telegraph/4)
    if (not 0<=noise<=.3 or not 0<speed<limit or not 0<state.speed_knots<limit
            or abs(speed-state.speed_knots)>.1*p.max_forward):
        return 0.
    return min(p.power_forward-state.engine_power,dt*p.power_forward/p.spool_forward)
