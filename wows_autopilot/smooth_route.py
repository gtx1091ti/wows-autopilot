"""Curvature-continuous route corners: ramp curvature, hold it, ramp back.

This is geometric construction with a supplied hull-clearance predicate, not
proof of game collision geometry or an exact inverse of ship dynamics.
"""
from math import atan2,ceil,cos,hypot,pi,sin,sqrt
from types import SimpleNamespace
import numpy as np


def simplify(points,tolerance):
    points=np.asarray(points,dtype=float)
    if len(points)<=2:return points
    delta=points[-1]-points[0];length=np.dot(delta,delta)
    if length<1e-12:raise ValueError('closed/degenerate route needs segmenting')
    u=np.clip((points-points[0])@delta/length,0,1)
    distances=np.linalg.norm(points-(points[0]+u[:,None]*delta),axis=1)
    i=int(np.argmax(distances))
    if distances[i]<=tolerance:return points[[0,-1]]
    return np.vstack((simplify(points[:i+1],tolerance)[:-1],simplify(points[i:],tolerance)))


def corner(turn,radius,ramp_length,ds=.015):
    angle=abs(turn)
    if not 1e-5<angle<pi*.9 or min(radius,ramp_length,ds)<=0:raise ValueError('bounded non-U-turn corner required')
    ramp=min(ramp_length,sqrt(angle*radius*ramp_length))
    peak=min(1/radius,angle/ramp);hold=max(0.,angle/peak-ramp);total=2*ramp+hold
    count=ceil(total/ds);step=total/count;sign=1 if turn>0 else -1
    x=y=h=0.;points=[(0.,0.)];angles=[0.];curvatures=[0.]
    for j in range(count):
        s=(j+.5)*step
        k=sign*peak*(s/ramp if s<ramp else ((total-s)/ramp if s>ramp+hold else 1.))
        middle=h+k*step*.5;x+=cos(middle)*step;y+=sin(middle)*step;h+=k*step
        points.append((x,y));angles.append(h);curvatures.append(k)
    # Symmetric curve intersects its input/output tangents at equal distances.
    span=np.array([1+cos(turn),sin(turn)]);trim=float(np.dot(points[-1],span)/np.dot(span,span))
    mismatch=float(np.linalg.norm(np.asarray(points[-1])-trim*span))
    if mismatch>.001 or abs(h-turn)>.001:raise ValueError('corner integration consistency failed')
    return {'points':np.asarray(points),'angles':np.asarray(angles),'curvature':np.asarray(curvatures),
            'trim':trim,'length':total,'peak_curvature':peak,'curvature_slope_bound':1/(radius*ramp_length)}


def construct(points,*,radius=1.15,ramp_length=.45,ds=.04):
    points=np.asarray(points,dtype=float);vectors=np.diff(points,axis=0);lengths=np.linalg.norm(vectors,axis=1)
    if np.any(lengths<1e-6):raise ValueError('duplicate route point')
    unit=vectors/lengths[:,None];turns={}
    for i in range(1,len(points)-1):
        before,after=unit[i-1],unit[i];turn=atan2(before[0]*after[1]-before[1]*after[0],float(np.dot(before,after)))
        if abs(turn)>1e-4:turns[i]=corner(turn,radius,ramp_length)
    for i,length in enumerate(lengths):
        required=turns.get(i,{}).get('trim',0)+turns.get(i+1,{}).get('trim',0)
        if required>length:raise ValueError('adjacent turns lack room for bounded curvature')
    result=[points[0]];headings=[]
    def line(end):
        start=np.asarray(result[-1]);distance=np.linalg.norm(end-start)
        if distance<1e-6:return
        for u in np.linspace(0,1,ceil(distance/ds)+1)[1:]:result.append(start+(end-start)*u)
    for i in range(1,len(points)-1):
        if i not in turns:line(points[i]);continue
        data=turns[i];u=unit[i-1];normal=np.array([-u[1],u[0]])
        begin=points[i]-u*data['trim'];line(begin)
        for p in data['points'][1:]:result.append(begin+u*p[0]+normal*p[1])
    line(points[-1]);result=np.asarray(result)
    return result,{'radius_lower_bound_km':radius,'curvature_slope_bound_per_km2':1/(radius*ramp_length),
                   'ramp_length_at_max_curvature_km':ramp_length,'corners':len(turns),'construction':'symmetric linear-curvature ramps with optional circular middle'}


def smooth_checked(points,clearance,*,radius=1.15,ramp_length=.45,start_heading_deg=None):
    attempts=[]
    for tolerance in (.03,.06,.1,.15,.25,.35,.5,.75):
        try:
            reduced=simplify(points,tolerance);path,metadata=construct(reduced,radius=radius,ramp_length=ramp_length)
            tangent=np.gradient(path,axis=0);heading=np.degrees(np.arctan2(tangent[:,0],tangent[:,1]))
            if start_heading_deg is not None and abs((heading[0]-start_heading_deg+180)%360-180)>2:
                raise ValueError('smoothed route no longer matches initial hull heading')
            clearances=[clearance(SimpleNamespace(x=p[0],north=p[1],heading_deg=h)) for p,h in zip(path,heading)]
            minimum=min(clearances)
            if minimum<0:raise ValueError('rounded hull envelope intersects land proxy')
            return {'available':True,'points':path,'metadata':{**metadata,'simplification_tolerance_km':tolerance,
                    'minimum_proxy_clearance_km':minimum,'live_verified':False},'attempts':attempts}
        except ValueError as error:attempts.append({'tolerance_km':tolerance,'reason':str(error)})
    return {'available':False,'attempts':attempts,'reason':'no curvature-and-clearance-feasible smoothing found'}
