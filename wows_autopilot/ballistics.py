"""Sourced drag/gravity model and interception geometry, offline prototype.

Atmosphere/drag follow WoWs ShipBuilder BallisticHelper and wows-toolkit's
BALLISTICS.md. Integration is RK4; game-time compression is an explicit input.
Results do not authorize firing or prove terrain clearance/hit probability.
"""
from dataclasses import dataclass
from math import sin,cos,radians,degrees,atan2,hypot,pi,sqrt,isfinite,copysign
from bisect import bisect_left

@dataclass(frozen=True)
class Shell:
    speed_m_s: float
    mass_kg: float
    caliber_m: float
    drag_coefficient: float

    def __post_init__(self):
        if not all(isfinite(v) and v>0 for v in (self.speed_m_s,self.mass_kg,self.caliber_m)) or not isfinite(self.drag_coefficient) or self.drag_coefficient<0:raise ValueError('invalid shell parameters')

def air_density(height):
    temperature=288.15-.0065*height
    if temperature<=0:raise ValueError('altitude outside atmospheric model')
    pressure=101325*(temperature/288.15)**(9.8*.0289644/8.31447/.0065)
    return pressure*.0289644/8.31447/temperature

def simulate(shell,elevation_degrees,dt=.02,launch_height_m=0):
    if not 0<dt<=.1 or not -5<=elevation_degrees<60 or launch_height_m<0:raise ValueError('invalid trajectory domain')
    k=.5*shell.drag_coefficient*pi*(shell.caliber_m/2)**2/shell.mass_kg
    state=(0.,float(launch_height_m),shell.speed_m_s*cos(radians(elevation_degrees)),shell.speed_m_s*sin(radians(elevation_degrees)))
    points=[(0.,*state)];clock=0
    def derivative(s):
        _,y,vx,vy=s;drag=k*air_density(max(0,y))*hypot(vx,vy)
        return (vx,vy,-drag*vx,-9.8-drag*vy)
    while clock<200:
        a=derivative(state);b=derivative(tuple(v+dt*d/2 for v,d in zip(state,a)))
        c=derivative(tuple(v+dt*d/2 for v,d in zip(state,b)));d=derivative(tuple(v+dt*q for v,q in zip(state,c)))
        new=tuple(v+dt*(aa+2*bb+2*cc+dd)/6 for v,aa,bb,cc,dd in zip(state,a,b,c,d))
        if new[1]<0:
            fraction=state[1]/(state[1]-new[1]) if state[1]>0 else 0
            impact=tuple(v+(w-v)*fraction for v,w in zip(state,new));clock+=dt*fraction
            points.append((clock,*impact))
            return {'range_m':impact[0],'physical_time_s':clock,'impact_speed_m_s':hypot(impact[2],impact[3]),
                    'impact_angle_degrees':degrees(atan2(abs(impact[3]),abs(impact[2]))),'elevation_degrees':elevation_degrees,'points':points}
        state=new;clock+=dt;points.append((clock,*state))
    raise ValueError('trajectory did not return to target elevation')

class FlightTable:
    def __init__(self,rows,time_multiplier):
        if not isfinite(time_multiplier) or time_multiplier<=0:raise ValueError('invalid time multiplier')
        self.rows=rows;self.time_multiplier=time_multiplier;self.ranges=[r['range_m']/1000 for r in rows]
        if len(rows)<2 or any(b<=a for a,b in zip(self.ranges,self.ranges[1:])):raise ValueError('flight ranges must strictly increase')

    def at(self,range_km):
        if not isfinite(range_km) or not self.ranges[0]<=range_km<=self.ranges[-1]:raise ValueError('range outside flight table')
        right=bisect_left(self.ranges,range_km)
        if right==0:row=dict(self.rows[0])
        else:
            left=right-1;weight=(range_km-self.ranges[left])/(self.ranges[right]-self.ranges[left])
            row={key:self.rows[left][key]+weight*(self.rows[right][key]-self.rows[left][key]) for key in self.rows[left]}
        row['flight_time_game_seconds']=row['physical_time_s']/self.time_multiplier
        return row

def build_table(shell,max_range_km,angle_step=.1,dt=.02):
    if max_range_km<=0 or not .01<=angle_step<=1:raise ValueError('invalid table parameters')
    rows=[]
    for index in range(int(45/angle_step)+1):
        result=simulate(shell,index*angle_step,dt=dt)
        row={k:v for k,v in result.items() if k!='points'}
        if rows and row['range_m']<=rows[-1]['range_m']:break
        rows.append(row)
        if row['range_m']>=max_range_km*1000:return rows
    raise ValueError('requested range not covered by low ballistic arc')

def release_geometry(origin,target,target_velocity,delay_seconds,own_velocity=(0,0)):
    """Pre-release linear extrapolation only; no projectile velocity inheritance."""
    if delay_seconds<0 or not all(isfinite(v) for v in (*origin,*target,*target_velocity,*own_velocity,delay_seconds)):raise ValueError('invalid release geometry')
    return (tuple(p+v*delay_seconds for p,v in zip(origin,own_velocity)),
            tuple(p+v*delay_seconds for p,v in zip(target,target_velocity)))

def intercept_constant_speed(origin,target,velocity,projectile_speed_km_s,max_range_km,launch_delay_s=0,own_velocity=(0,0)):
    launch,target_at_release=release_geometry(origin,target,velocity,launch_delay_s,own_velocity)
    result=intercept_constant_speed_at_release(launch,target_at_release,velocity,projectile_speed_km_s,max_range_km)
    if result:result['impact_after_seconds']+=launch_delay_s
    return result

def intercept_constant_speed_at_release(origin,target,velocity,projectile_speed_km_s,max_range_km):
    values=(*origin,*target,*velocity,projectile_speed_km_s,max_range_km)
    if not all(isfinite(v) for v in values) or projectile_speed_km_s<=0 or max_range_km<=0:raise ValueError('invalid interception inputs')
    launch=tuple(origin);r=tuple(p-o for p,o in zip(target,launch))
    a=sum(v*v for v in velocity)-projectile_speed_km_s**2;b=2*sum(x*v for x,v in zip(r,velocity));c=sum(x*x for x in r)
    roots=[]
    if abs(a)<1e-12:
        if abs(b)>1e-12:roots=[-c/b]
    else:
        discriminant=b*b-4*a*c
        if discriminant>=0:
            q=-.5*(b+copysign(sqrt(discriminant),b));roots=[q/a]
            if abs(q)>1e-12:roots.append(c/q)
    roots=[t for t in roots if t>0 and projectile_speed_km_s*t<=max_range_km]
    if not roots:return None
    t=min(roots);point=tuple(p+v*t for p,v in zip(target,velocity))
    return {'flight_time_game_seconds':t,'impact_after_seconds':t,'aim_point_km':point,
            'launch_point_km':launch,'projectile_distance_km':projectile_speed_km_s*t,
            'bearing_degrees':degrees(atan2(point[0]-launch[0],point[1]-launch[1]))%360,
            'target_motion_assumption':'constant world velocity','weapon_release_authorized':False}

def intercept_shell(origin,target,velocity,flight_table,max_range_km,launch_delay_s=0,own_velocity=(0,0)):
    launch,target_at_release=release_geometry(origin,target,velocity,launch_delay_s,own_velocity)
    result=intercept_shell_at_release(launch,target_at_release,velocity,flight_table,max_range_km)
    if result:result['impact_after_seconds']+=launch_delay_s
    return result

def intercept_shell_at_release(origin,target,velocity,flight_table,max_range_km):
    values=(*origin,*target,*velocity,max_range_km)
    if not all(isfinite(v) for v in values) or max_range_km<=0:raise ValueError('invalid shell interception inputs')
    launch=tuple(origin);r=tuple(p-o for p,o in zip(target,launch))
    if hypot(*r)<1e-9:return None
    maximum_time=flight_table.at(max_range_km)['flight_time_game_seconds']
    a=sum(v*v for v in velocity);b=2*sum(x*v for x,v in zip(r,velocity));c=sum(x*x for x in r)-max_range_km**2
    left=0;right=maximum_time
    if a>1e-12:
        discriminant=b*b-4*a*c
        if discriminant<0:return None
        left=max(left,(-b-sqrt(discriminant))/(2*a));right=min(right,(-b+sqrt(discriminant))/(2*a))
    elif c>0:return None
    if left>right:return None
    def residual(t):
        point=tuple(p+v*t for p,v in zip(target,velocity));distance=hypot(point[0]-launch[0],point[1]-launch[1])
        data=flight_table.at(min(distance,max_range_km))
        return data['flight_time_game_seconds']-t,point,distance,data
    previous_t=left;previous=residual(left)[0];bracket=None
    for i in range(1,97):
        t=left+(right-left)*i/96;current=residual(t)[0]
        if previous>=0 and current<=0:bracket=(previous_t,t);break
        previous_t,previous=t,current
    if bracket is None:return None
    low,high=bracket
    for _ in range(35):
        t=(low+high)/2;error,point,distance,data=residual(t)
        if abs(error)<.0001:
            return {'flight_time_game_seconds':t,'impact_after_seconds':t,
                    'aim_point_km':point,'launch_point_km':launch,'range_km':distance,
                    'bearing_degrees':degrees(atan2(point[0]-launch[0],point[1]-launch[1]))%360,
                    'ballistic_elevation_degrees':data['elevation_degrees'],
                    'impact_speed_m_s':data['impact_speed_m_s'],'target_motion_assumption':'constant world velocity',
                    'time_multiplier':flight_table.time_multiplier,'mathematically_converged':True,
                    'weapon_release_authorized':False}
        if error>0:low=t
        else:high=t
    return None
