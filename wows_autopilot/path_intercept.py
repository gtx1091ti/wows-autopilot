"""Interception against supplied target-motion branches, after projectile release."""
from bisect import bisect_right
from math import hypot,isfinite,sqrt,atan2,degrees

class TargetPath:
    def __init__(self,points):
        self.points=tuple(points);self.times=[p[0] for p in points]
        if len(points)<2 or self.times[0]!=0 or any(not all(isfinite(v) for v in p) for p in points):raise ValueError('finite target path starting at t=0 required')
        if any(b<=a for a,b in zip(self.times,self.times[1:])):raise ValueError('target times must increase')

    def at(self,t):
        if not 0<=t<=self.times[-1]:raise ValueError('target path does not cover flight time')
        right=min(bisect_right(self.times,t),len(self.points)-1);left=right-1
        a,b=self.points[left],self.points[right];weight=(t-a[0])/(b[0]-a[0])
        return a[1]+weight*(b[1]-a[1]),a[2]+weight*(b[2]-a[2])

def intercept_path(origin,target_path,time_of_flight,max_range_km):
    """time_of_flight(range_km) returns game seconds. Origin is fixed at release.

Piecewise target segments are clipped to weapon range before root finding.
The function does not accept shooter speed or a camera state.
"""
    if not all(isfinite(v) for v in (*origin,max_range_km)) or max_range_km<=0:raise ValueError('invalid origin/range')
    maximum_time=min(time_of_flight(max_range_km),target_path.times[-1])
    for a,b in zip(target_path.points,target_path.points[1:]):
        if a[0]>maximum_time:break
        lo,hi=a[0],min(b[0],maximum_time);dt=b[0]-a[0]
        velocity=((b[1]-a[1])/dt,(b[2]-a[2])/dt)
        r=(a[1]-velocity[0]*a[0]-origin[0],a[2]-velocity[1]*a[0]-origin[1])
        aa=sum(v*v for v in velocity);bb=2*sum(x*v for x,v in zip(r,velocity));cc=sum(x*x for x in r)-max_range_km**2
        if aa<1e-12:
            if cc>0:continue
        else:
            discriminant=bb*bb-4*aa*cc
            if discriminant<0:continue
            lo=max(lo,(-bb-sqrt(discriminant))/(2*aa));hi=min(hi,(-bb+sqrt(discriminant))/(2*aa))
        if lo>hi:continue
        def residual(t):
            point=target_path.at(t);distance=hypot(point[0]-origin[0],point[1]-origin[1])
            return time_of_flight(min(distance,max_range_km))-t,point,distance
        if residual(lo)[0]<0 or residual(hi)[0]>0:continue
        for _ in range(40):
            t=(lo+hi)/2;error,point,distance=residual(t)
            if abs(error)<1e-5:
                if t<1e-6:return None
                return {'flight_time_game_seconds':t,'aim_point_km':point,'launch_point_km':tuple(origin),'range_km':distance,
                        'bearing_degrees':degrees(atan2(point[0]-origin[0],point[1]-origin[1]))%360,
                        'mathematically_converged':True,'weapon_release_authorized':False}
            if error>0:lo=t
            else:hi=t
    return None

def summarize_aim_region(solutions):
    solved=[s for s in solutions if s['solution'] is not None]
    points=[s['solution']['aim_point_km'] for s in solved]
    diameter=max((hypot(a[0]-b[0],a[1]-b[1]) for a in points for b in points),default=0)*1000
    return {'hypotheses':len(solutions),'solved_hypotheses':len(solved),'aim_region_diameter_m':diameter if points else None,
            'flight_time_range_s':[min(s['solution']['flight_time_game_seconds'] for s in solved),max(s['solution']['flight_time_game_seconds'] for s in solved)] if solved else None,
            'probability_interpretation':None,'is_statistical_confidence_interval':False,'weapon_release_authorized':False}
