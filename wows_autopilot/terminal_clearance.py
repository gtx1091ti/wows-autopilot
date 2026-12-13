"""Full-duration neutral-stop and overshoot extension checks in corner-origin map km."""
from dataclasses import replace
from math import cos,hypot,isfinite,log,radians,sin

from .control_feedback import ControlFeedback,navigation_interval
from .control_rollout import Controls
from .navigation_receipts import after_key
from .navigation_validation import CENTER_CLEARANCE_KM,segment_distance

DRIFT_S=60.


def _receipt_key(current,receipt):
    old=getattr(current,receipt['axis']);new=receipt['value']
    if receipt['axis']=='telegraph':return 'w' if new>old else 's'
    return 'e' if new>old else 'q'


def neutral_trace(model,state,current,rudder,hold,delay,stretch,platform_reference=None,receipt=None):
    """Use observed per-axis receipts. There is no direct input backend.
    receipt: an in-flight pulse ({axis,value,age_s}) landing at max(0, delay-age)."""
    control=current
    feedback=ControlFeedback(replan_missed_input=True)
    pending=None;last_sent=-10
    if receipt and getattr(current,receipt['axis'])!=receipt['value']:
        key=_receipt_key(current,receipt)
        feedback.submitted(key,current,replace(current,**{receipt['axis']:receipt['value']}),-1,-receipt['age_s'])
        pending=(max(0.,delay-receipt['age_s']),key);last_sent=-receipt['age_s']
    points=[state]
    platform_used=False
    for tick in range(321):
        t=tick*.25
        if pending and t>=pending[0]:
            control=after_key(control,pending[1]);pending=None
        if tick%2==0:
            feedback.acknowledge(control,tick,t)
            target=Controls(0,rudder if t<hold and abs(state.speed_knots)>=1 else 0)
            key=feedback.preview_key(control,target,tick,t)
            if key and t-last_sent>=navigation_interval(key):
                feedback.submitted(key,control,target,tick,t)
                pending=(t+delay,key);last_sent=t
            if (not pending and control==Controls(0,0) and abs(state.speed_knots)<.05 and
                    abs(state.rudder_fraction)<.025 and abs(state.yaw_rate_deg_s)<.12):
                return points,True,platform_used
        branch=model.alternative_platform(control,platform_reference) if platform_reference is not None else None
        platform_used|=branch is not None
        new=model.advance(state,control,.25/stretch,branch)
        state=replace(new,x=state.x+(new.x-state.x)*stretch,north=state.north+(new.north-state.north)*stretch)
        points.append(state)
    # In v8 a downshifted ship with small astern way, zero power and neutral
    # controls can slow by quadratic drag alone. Bound the remaining sweep
    # to the speed threshold analytically rather than treating 80 s as land.
    # The continuous solution upper-bounds travel with the explicit drag step.
    if (pending is None and control==Controls(0,0) and state.speed_knots<=-.05
            and state.engine_power==0 and state.engine_downshift and state.engine_previous_gear==0
            and state.rudder_fraction==0 and abs(state.yaw_rate_deg_s)<1e-10 and abs(state.course_slip_deg)<1e-7):
        engine=model.parameters.propulsion
        drag=engine.power_reverse/engine.max_reverse**2
        scale=model.kinematics.get('km_per_second_per_knot',model.parameters.km_per_second_per_knot)
        # dv/dt=-drag*v^2: travel to the threshold is ln(v0/.05)/drag, which for
        # a stopped ship's HUD-band speed (~0.15 kn) is hours of drift. Bound
        # it by DRIFT_S more seconds (ln(1+drag*v0*T)/drag <= v0*T); the loop
        # revalidates every frame, so later drift is re-observed (ruling 2026-12-07).
        v0=abs(state.speed_knots)
        distance=stretch*scale*min(log(v0/.05),log(1+drag*v0*DRIFT_S))/drag
        heading=radians(state.heading_deg)
        points.append(replace(state,x=state.x-distance*sin(heading),north=state.north-distance*cos(heading),
                              speed_knots=-.05))
        return points,True,platform_used
    return points,False,platform_used


def swept_gap(a,b,width,height,circles):
    ax,an=a;bx,bn=b
    return min(ax,an,width-ax,height-an,bx,bn,width-bx,height-bn,
               min((segment_distance(ax-x,an-n,bx-x,bn-n)-radius for x,n,radius in circles),default=float('inf')))


def _validate_terminal_state(model,state,current,arena,goal,approach_from,rudder,hold,receipt=None):
    width,height=arena['widthKm'],arena['heightKm']
    circles=[(o['x']+width/2,o['n']+height/2,o['radiusKm']) for o in arena['obstacles']]
    dx=goal['x']-approach_from['x'];dn=goal['n']-approach_from['n'];length=hypot(dx,dn)
    if (not isfinite(length) or length<=0 or type(rudder) is not int or abs(rudder)>2
            or not isfinite(hold) or not 0<=hold<=30):
        raise ValueError('invalid terminal arrival geometry or braking program')
    ux,un=dx/length,dn/length
    gx,gn=goal['x']+width/2,goal['n']+height/2
    extension=swept_gap((gx,gn),(gx+.075*ux,gn+.075*un),width,height,circles)
    if extension<CENTER_CLEARANCE_KM:
        return dict(allowed=False,reason='terminal_extension_blocked',extension_gap_km=extension,branches=[])
    results=[]
    for delay in (.5,1.,2.):
        for stretch in (1.,1.04):
            for reference in (None,0,50):
                points,stopped,used=neutral_trace(model,state,current,rudder,hold,delay,stretch,reference,receipt)
                if reference is not None and not used:continue
                gap=extension;previous=(state.x,state.north)
                for s in points[1:]:
                    point=(s.x,s.north);gap=min(gap,swept_gap(previous,point,width,height,circles));previous=point
                end=points[-1]
                # The branch may stop off the centerline; also check the full
                # forward extension shifted by that branch's lateral offset.
                lateral=-(end.x-gx)*un+(end.north-gn)*ux
                edge=(gx-un*lateral,gn+ux*lateral)
                gap=min(gap,swept_gap(edge,(edge[0]+.075*ux,edge[1]+.075*un),width,height,circles))
                results.append(dict(delay=delay,stretch=stretch,platform_reference=reference,minimum_km=gap,
                                    stopped=stopped,end_error_km=hypot(end.x-gx,end.north-gn)))
    ok=all(r['stopped'] and r['minimum_km']>=CENTER_CLEARANCE_KM for r in results)
    return dict(allowed=ok,reason='clear' if ok else 'terminal_stop_path_unavailable',
                extension_gap_km=extension,branches=results)


def validate_terminal_terrain(model,state,current,arena,goal,approach_from,rudder,hold,*,initial_commit=False,receipt=None):
    speeds=[state.speed_knots]
    if abs(state.speed_knots)>=.05:
        speeds.extend((state.speed_knots-0.1,state.speed_knots+0.1))
    proofs=[_validate_terminal_state(model,replace(state,speed_knots=speed),current,arena,goal,approach_from,rudder,hold,receipt)
            for speed in speeds]
    branches=[dict(branch,initial_speed_kn=speed) for speed,proof in zip(speeds,proofs) for branch in proof['branches']]
    result=dict(proofs[0],branches=branches)
    rejected=next((proof for proof in proofs if not proof['allowed']),None)
    if rejected:
        result.update(allowed=False,reason=rejected['reason'])
    elif initial_commit and any(branch['end_error_km']>.075 for branch in branches):
        result.update(allowed=False,reason='terminal_endpoint_outside_radius')
    return result
