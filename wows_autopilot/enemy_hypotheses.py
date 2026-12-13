"""Bounded enemy-motion hypotheses for offline tactical design.

Bounds are explicit assumptions, not claims about hidden enemy controls.
No probability is assigned to a branch without evidence.
"""
from dataclasses import dataclass
from math import atan2,cos,degrees,hypot,isfinite,radians,sin

@dataclass(frozen=True)
class EnemyBounds:
    max_speed_km_s: float
    acceleration_km_s2: float
    braking_km_s2: float
    max_turn_deg_s: float
    yaw_acceleration_deg_s2: float
    source: str

    def __post_init__(self):
        if not self.source or not all(isfinite(v) and v>0 for v in (self.max_speed_km_s,self.acceleration_km_s2,
                  self.braking_km_s2,self.max_turn_deg_s,self.yaw_acceleration_deg_s2)):
            raise ValueError('finite positive bounds and provenance required')

BRANCHES=('maintain','turn_port','turn_starboard','close_distance','lead_intercept','brake')

def predict(contact,own_trajectory,branch,bounds):
    if branch not in BRANCHES:raise ValueError('unknown motion hypothesis')
    x,n=contact['x'],contact['north'];vx,vn=contact['vx'],contact['vn'];speed=hypot(vx,vn)
    if not all(isfinite(v) for v in (x,n,vx,vn)):raise ValueError('non-finite enemy observation')
    if speed>bounds.max_speed_km_s+1e-6:raise ValueError('observed speed exceeds supplied hypothesis bound')
    heading=degrees(atan2(vx,vn)) if speed>1e-8 else contact.get('heading_degrees')
    if heading is None and branch!='maintain':raise ValueError('stationary target heading unknown')
    heading=heading or 0;yaw=contact.get('observed_yaw_rate_deg_s',0);previous=0;path=[]
    if not isfinite(heading) or not isfinite(yaw) or abs(yaw)>bounds.max_turn_deg_s:raise ValueError('observed turning exceeds supplied bounds')
    for elapsed,own in own_trajectory:
        remaining=elapsed-previous
        if remaining<=0:raise ValueError('trajectory times must increase')
        while remaining>1e-9:
            dt=min(.25,remaining)
            if branch=='maintain':x+=vx*dt;n+=vn*dt
            else:
                target_yaw=0;target_speed=speed
                if branch in ('turn_port','turn_starboard'):
                    target_yaw=(-1 if branch=='turn_port' else 1)*bounds.max_turn_deg_s
                elif branch in ('close_distance','lead_intercept'):
                    lookahead=10 if branch=='lead_intercept' else 0
                    own_speed=getattr(own,'speed_knots',0)*.0026854
                    target_x=own.x+sin(radians(own.heading_deg))*own_speed*lookahead
                    target_n=own.north+cos(radians(own.heading_deg))*own_speed*lookahead
                    bearing=degrees(atan2(target_x-x,target_n-n));error=(bearing-heading+180)%360-180
                    target_yaw=max(-bounds.max_turn_deg_s,min(bounds.max_turn_deg_s,error/2))
                    target_speed=bounds.max_speed_km_s
                elif branch=='brake':target_speed=0
                change=bounds.yaw_acceleration_deg_s2*dt
                new_yaw=yaw+max(-change,min(change,target_yaw-yaw))
                rate=bounds.acceleration_km_s2 if target_speed>speed else bounds.braking_km_s2
                new_speed=speed+max(-rate*dt,min(rate*dt,target_speed-speed))
                midpoint=heading+(yaw+new_yaw)*dt/4
                travel=(speed+new_speed)*dt/2
                x+=sin(radians(midpoint))*travel;n+=cos(radians(midpoint))*travel
                heading=(heading+(yaw+new_yaw)*dt/2)%360;yaw=new_yaw;speed=new_speed
            remaining-=dt
        path.append({'time':elapsed,'x':x,'north':n,'speed_km_s':speed,'heading_degrees':heading})
        previous=elapsed
    return {'branch':branch,'probability':None,'bounds_source':bounds.source,'path':path}
