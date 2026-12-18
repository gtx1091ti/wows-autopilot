"""Independent Python degraded-mode terrain certificate (mirror of degraded_robust.js).

Ack-paced convergence toward one control, worst over platform x ACK {0.5, 2.0} s x
response {1.00, 1.04}; horizon >=16 s, extended until terrain stops closing (<=60 s).
Interpolated-field bounds in (-80, +1) m are refined on the authenticated alpha squares
with a continuous swept-capsule lower bound.
"""
from dataclasses import replace
from math import radians
import time
import numpy as np
from .control_rollout import Controls
from .terrain_field import capsule_clearance

DELAYS=(.5,2.0);FACTORS=(1.00,1.04);REFS=(None,'high','low')
STEP=.25;MIN_TICKS=64;MAX_TICKS=240;OPEN_TICKS=8
PASS_KM=.001;REFINE_LOW_KM=-.080;REFINE_SKIP_KM=.030;AGREE_KM=.001;HARD_CAP_MS=200.
AXIS=.28205-.0336


def _next(c,t):
    if c.telegraph!=t.telegraph:return Controls(c.telegraph+(1 if t.telegraph>c.telegraph else -1),c.rudder)
    if c.rudder!=t.rudder:return Controls(c.telegraph,c.rudder+(1 if t.rudder>c.rudder else -1))
    return c


def platform_for(c,ref):
    if ref is None or abs(c.rudder)!=2:return None
    if c.telegraph==2:return (2,15.75,1.0)
    if c.telegraph==3:return (3,25.77,.968) if ref=='high' else (3,21.30,.945)
    return None


def schedule(current,desired,pending,delay):
    c=current;out=[];p=None
    carried=list(pending) if isinstance(pending,(tuple,list)) else ([pending] if pending else [])
    for i in range(MAX_TICKS):
        t=i*STEP
        for receipt in tuple(carried):
            if t>=receipt['remaining_s']-1e-9:
                c=replace(c,**{receipt['axis']:receipt['value']});carried.remove(receipt)
        if p and t>=p[0]-1e-9:c=p[1];p=None
        if i%2==0 and p is None and not carried:
            target=_next(c,desired)
            if target!=c:p=(t+delay,target)
        out.append(c)
    return out


REST_KN=.5;REST_YAW=.05


def horizon_end(gaps,complete):
    """Full 60 s horizon (ruling revised 2026-12-07); see degraded_robust.js."""
    return len(gaps)-1 if complete else -1


def at_rest(s,controls,i):
    last=controls[MAX_TICKS-1];c=controls[max(0,i-1)]
    return (last.telegraph==0 and c==last and abs(s.speed_knots)<REST_KN and abs(s.yaw_rate_deg_s)<REST_YAW)


def swept_lower(a,b,ga,gb,axis=AXIS):
    travel=np.hypot(b[0]-a[0],b[1]-a[1])
    yaw=radians(abs((b[2]-a[2]+180)%360-180))
    return min(ga,gb)-.5*(travel+axis*yaw)


def refine(alpha,a,b,ga,gb,depth=0,skip_above=np.inf):
    bound=swept_lower(a,b,ga,gb,getattr(alpha,'axis',AXIS))
    if bound>.03 or bound>=skip_above or (bound>0 and min(ga,gb)-bound<=.0005) or min(ga,gb)<=0 or depth>=12:return bound
    mid=((a[0]+b[0])/2,(a[1]+b[1])/2,a[2]+((b[2]-a[2]+180)%360-180)/2)
    gm=alpha.gap(*mid)
    left=refine(alpha,a,mid,ga,gm,depth+1,skip_above)
    return min(left,refine(alpha,mid,b,gm,gb,depth+1,min(skip_above,left)))


def certificate(model,start,current,desired,pending,binding,width,height,*,deadline_ms=HARD_CAP_MS):
    t0=time.perf_counter();branches=[]
    for delay in DELAYS:
        controls=schedule(current,desired,pending,delay)
        eligible=not getattr(model,'kinematics',{}).get('fleet_response') and any(platform_for(c,'high') is not None for c in controls)
        for factor in FACTORS:
            for ref in (REFS if eligible else (None,)):
                s=start;poses=[(s.x-width/2,s.north-height/2,s.heading_deg)];i=0
                while i<MAX_TICKS:
                    until=min(MAX_TICKS,i+16)
                    while i<until:
                        c=controls[i]
                        n=model.advance(s,c,STEP/factor,platform_for(c,ref))
                        s=replace(n,x=s.x+(n.x-s.x)*factor,north=s.north+(n.north-s.north)*factor)
                        poses.append((s.x-width/2,s.north-height/2,s.heading_deg));i+=1
                    if i>=MIN_TICKS and at_rest(s,controls,i):break
                gaps=capsule_clearance(binding.field,poses);end=len(poses)-1
                branches.append(dict(delay=delay,factor=factor,ref=ref,poses=poses,gaps=gaps,end=end,
                                     interpolated=float(gaps[:end+1].min())))
    interpolated=min(b['interpolated'] for b in branches)
    worst=min(branches,key=lambda b:b['interpolated'])
    out=dict(interpolated_km=interpolated,exact_py_km=None,used_km=interpolated,trigger=None,
             branch_count=len(branches),worst_branch=dict(delay=worst['delay'],factor=worst['factor'],ref=worst['ref']))
    if REFINE_LOW_KM<interpolated<PASS_KM:
        alpha=getattr(binding,'alpha',None)
        if alpha is None:out['trigger']='alpha_unavailable'
        else:
            r0=time.perf_counter();exact=np.inf;timeout=False;refined=0
            for b in branches:
                cache={}
                def gap(i):
                    if i not in cache:cache[i]=alpha.gap(*b['poses'][i])
                    return cache[i]
                lower=np.inf
                order=sorted((min(b['gaps'][i],b['gaps'][i-1]),i) for i in range(1,b['end']+1))
                for g,i in order:
                    if g>=REFINE_SKIP_KM or g>=lower:lower=min(lower,max(g,min(lower,REFINE_SKIP_KM)));continue
                    if (time.perf_counter()-t0)*1000>deadline_ms:timeout=True;break
                    lower=min(lower,refine(alpha,b['poses'][i-1],b['poses'][i],gap(i-1),gap(i),0,lower));refined+=1
                if timeout:break
                b['exact']=float(lower)
                if lower<exact:exact=float(lower);worst=b
            out['refine_ms']=(time.perf_counter()-r0)*1000
            if timeout:out['trigger']='refinement_timeout_interpolated_used'
            else:
                out.update(exact_py_km=exact,used_km=exact,trigger='interpolated_in_refinement_band',refined_segments=refined,
                           worst_branch=dict(delay=worst['delay'],factor=worst['factor'],ref=worst['ref']))
    out['total_ms']=(time.perf_counter()-t0)*1000
    return out


def combine(js,py):
    """Decision uses the smaller bound; exact bounds differing by >1 m raise an alarm."""
    used=min(js['used_km'],py['used_km'])
    disagreement=(js.get('exact_js_km') is not None and py.get('exact_py_km') is not None and
                  abs(js['exact_js_km']-py['exact_py_km'])>AGREE_KM)
    return dict(interpolated_js_km=js['interpolated_km'],interpolated_py_km=py['interpolated_km'],
                exact_js_km=js.get('exact_js_km'),exact_py_km=py.get('exact_py_km'),used_km=used,
                passed=used>=PASS_KM,geometry_disagreement=disagreement,
                js_trigger=js.get('trigger'),py_trigger=py.get('trigger'),
                js_ms=js.get('total_ms'),py_ms=py.get('total_ms'))
