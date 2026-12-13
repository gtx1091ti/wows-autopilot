"""Offline maneuver/turret rehearsal. No client or input adapters are imported.

Angles constrain exposure, not armor immunity. Enemy timing, clearance and initial
turret states are explicit scenario inputs, never inferred from one muzzle flash.
"""
from dataclasses import dataclass
from math import atan2,degrees,hypot,isfinite
from .firing_arcs import available
from .contact_memory import contact_geometry
from .engagement import angle_off_axis
from .control_rollout import Controls,step


def signed(angle):return (angle+180)%360-180


@dataclass(frozen=True)
class Turret:
    name: str
    base: float
    sector: tuple
    dead_zones: tuple
    degrees_per_second: float
    barrels: int

    def destination(self,relative_bearing,current):
        local=signed(relative_bearing-self.base)
        start,end=self.sector
        if start==end:return current+signed(local-current)
        width=(end-start)%360
        choices=[local+360*k for k in range(-2,3) if start-1e-9<=local+360*k<=start+width+1e-9]
        if choices:return min(choices,key=lambda x:abs(x-current))
        # Train to the reachable edge while the hull opens the firing sector.
        return min((start,start+width),key=lambda x:(abs(signed(local-x)),abs(x-current)))

    def can_bear(self,bearing):
        return available(bearing,{'horizSector':self.sector,'deadZone':self.dead_zones},self.base)


class TurretBank:
    def __init__(self,mounts,initial_relative_bearing):
        self.mounts=tuple(mounts)
        if not self.mounts or any(m.degrees_per_second<=0 for m in mounts):raise ValueError('positive mount rotation rates required')
        self.angles={m.name:m.destination(initial_relative_bearing,0.) for m in mounts}

    def advance(self,relative_bearing,dt):
        if not isfinite(dt) or not 0<=dt<=1:raise ValueError('bounded turret integration step required')
        for m in self.mounts:
            current=self.angles[m.name];goal=m.destination(relative_bearing,current);limit=m.degrees_per_second*dt
            self.angles[m.name]=current+max(-limit,min(limit,goal-current))
        return self.status(relative_bearing)

    def status(self,relative_bearing):
        return [{'name':m.name,'barrels':m.barrels,'relative_yaw_degrees':(self.angles[m.name]+m.base)%360,
                 'in_arc':m.can_bear(relative_bearing),
                 'aligned':abs(signed(relative_bearing-m.base-self.angles[m.name]))<=.5,
                 'remaining_traverse_s':abs(m.destination(relative_bearing,self.angles[m.name])-self.angles[m.name])/m.degrees_per_second}
                for m in self.mounts]


def bearing_to(state,contact,t):
    return contact_geometry(state,contact,t)['bearing_degrees']


def exposure(state,contacts,t,axis_limit=30.):
    """All BB firing lanes, including uncertain/unspotted threats and >12 km."""
    rows=[]
    for c in contacts:
        if c['kind']!='Battleship' or c.get('incoming_lane_clear') is False:continue
        g=contact_geometry(state,c,t)
        if g['nearest_possible_distance_km']>c.get('main_range_km',25.):continue
        rows.append({'id':c['id'],'bearing':g['bearing_degrees'],'angle':g['worst_axis_angle_degrees'],
            'angular_uncertainty':g['angular_radius_degrees'],'limit':c.get('axis_limit',axis_limit)})
    return rows


def heading_corridor(state,contacts,t):
    rows=exposure(state,contacts,t)
    return [h for h in range(360) if all(min(90,angle_off_axis(r['bearing'],h)+r['angular_uncertainty'])<=r['limit'] for r in rows)]


def assess_exposure(state,contacts,t,*,temporary_limit=42.):
    rows=exposure(state,contacts,t);violations=[];temporary=[]
    for row in rows:
        if row['angle']<=row['limit']:continue
        c=next(c for c in contacts if c['id']==row['id'])
        earliest=c.get('earliest_possible_impact_s')
        incoming=c.get('incoming_impact_windows_s',[])
        known_gap=(c.get('all_main_mounts_timing_known') is True and c.get('incoming_shells_accounted') is True
                   and isinstance(earliest,(int,float)) and t+2.<earliest
                   and not any(a<=t+2. and b>=t-2. for a,b in incoming))
        if known_gap and row['angle']<=temporary_limit:temporary.append(row['id'])
        else:violations.append(row['id'])
    return {'rows':rows,'violations':violations,'temporary_exposure':temporary}


def opening_trace(initial,target,parameters,duration=40.,open_at=35.,close_at=25.):
    """Feedback open/countersteer/center; one latched rudder step per .5 s."""
    state=initial;applied=Controls(3,0);phase='open';result=[(0.,state,phase)];events=[]
    next_input=.5
    for tick in range(1,round(duration/.25)+1):
        t=(tick-1)*.25
        relative=signed(bearing_to(state,target,t)-state.heading_deg);angle=abs(relative)
        if phase=='open' and angle>=open_at:
            phase='recover';events.append({'t':t,'event':'countersteer_started'})
        if phase=='recover' and angle<=close_at:
            phase='hold';events.append({'t':t,'event':'defensive_angle_recovered'})
        side=1 if relative>=0 else -1
        desired=Controls(3,-side if phase=='open' else side if phase=='recover' else 0)
        if t>=next_input-1e-9:
            if applied.rudder!=desired.rudder:applied=Controls(3,applied.rudder+(1 if desired.rudder>applied.rudder else -1))
            next_input=t+.5
        state=step(state,applied,parameters,.25);result.append((tick*.25,state,phase))
    return result,events


def evaluate(trace,contacts,main_target,secondary_target,mounts,envelope,*,required_barrels=8,
             initial_aim_bearing=None,ready_at=0.,recovery_by=None,secondary_range=12.5):
    initial=trace[0][1]
    aim=bearing_to(initial,main_target,0)-initial.heading_deg if initial_aim_bearing is None else initial_aim_bearing
    bank=TurretBank(mounts,aim);rows=[];previous=0.;first_candidate=None;secondary_integral=0.
    failures=[];recovery=[];ready_since=None
    for t,state,phase in trace:
        relative=signed(bearing_to(state,main_target,t)-state.heading_deg)
        turrets=bank.advance(relative,t-previous)
        aligned=sum(r['barrels'] for r in turrets if r['aligned'] and r['in_arc'])
        if aligned>=required_barrels and t>=ready_at:
            if ready_since is None:ready_since=t
        else:ready_since=None
        assessment=assess_exposure(state,contacts,t)
        if assessment['violations']:failures.append({'t':t,'ids':assessment['violations']})
        sec=contact_geometry(state,secondary_target,t)
        sec_known=(secondary_target.get('currently_visible',True) and secondary_target.get('line_of_fire_known_clear') is True
                   and sec['center_distance_km']+sec['position_uncertainty_km']<=secondary_range)
        fraction=envelope.at(sec['bearing_degrees']-state.heading_deg)['secondary'] if sec_known else 0.
        secondary_integral+=fraction*(t-previous)
        main_g=contact_geometry(state,main_target,t)
        candidate=(t>=max(.8,ready_at) and ready_since is not None and t-ready_since>=.5 and not assessment['violations']
                   and main_target.get('currently_visible',True) and main_target.get('line_of_fire_known_clear') is True
                   and main_g['center_distance_km']+main_g['position_uncertainty_km']<=16.)
        if candidate and first_candidate is None:first_candidate={'t':t,'barrels':aligned,'speed_knots':state.speed_knots}
        if recovery_by is not None and t>=recovery_by:
            recovery.append(not any(r['angle']>r['limit'] for r in assessment['rows'])
                            and abs(state.rudder_fraction)<.05 and abs(state.yaw_rate_deg_s)<.3)
        corridor=heading_corridor(state,contacts,t) if t%1.==0 else None
        rows.append({'t':t,'x':state.x,'north':state.north,'heading':state.heading_deg,'speed':state.speed_knots,
            'phase':phase,'relative_target_angle':relative,'secondary_fraction':fraction,'aligned_barrels':aligned,
            'main_target':main_target['id'],'secondary_target':secondary_target['id'],'turrets':turrets,
            'worst_exposure_angle':max((r['angle'] for r in assessment['rows']),default=0.),
            'violations':assessment['violations'],'temporary_exposure':assessment['temporary_exposure'],
            'corridor_heading_count':len(corridor) if corridor is not None else None})
        previous=t
    recovery_ok=recovery_by is None or bool(recovery) and all(recovery)
    supported=not failures and recovery_ok and first_candidate is not None
    no_corridor=next((r['t'] for r in rows if r['corridor_heading_count']==0),None)
    return {'supported_in_scenario':supported,'candidate_salvo':first_candidate,
        'planned_salvo':first_candidate if supported else None,'first_exposure_violation':failures[0] if failures else None,
        'first_empty_heading_corridor_s':no_corridor,'recovery_confirmed_in_model':recovery_ok,
        'max_exposure_angle':max(r['worst_exposure_angle'] for r in rows),
        'mean_secondary_nominal_access':secondary_integral/trace[-1][0],
        'distance_travelled_km':sum(hypot(b[1].x-a[1].x,b[1].north-a[1].north) for a,b in zip(trace,trace[1:])),
        'rows':rows,'weapon_release_authorized':False,'game_inputs_sent':0}


def switch_rehearsal(mounts,old_bearing,new_bearing,*,reload_remaining=27.,hull_yaw_rate=0.,target_bearing_rate=0.):
    bank=TurretBank(mounts,old_bearing);rows=[];first=None
    for tick in range(241):
        t=tick*.25;relative=new_bearing+(target_bearing_rate-hull_yaw_rate)*t
        status=bank.advance(relative,.25 if tick else 0.)
        count=sum(r['barrels'] for r in status if r['aligned'] and r['in_arc'])
        if count==sum(m.barrels for m in mounts) and first is None:first=t
        if tick%4==0:rows.append({'t':t,'aligned_barrels':count,'turrets':status,'relative_target_angle':relative})
    return {'old_bearing':old_bearing,'new_bearing':new_bearing,'reload_remaining_s':reload_remaining,
        'all_mounts_on_target_s':first,'additional_wait_after_reload_s':None if first is None else max(0,first-reload_remaining),
        'rows':rows,'rotation_rates_are_nominal':True,'actual_mount_angles_known':False}


def salvo_gate(*,camera_owner,lock_confirmed,fresh_solution,path_clear,exposure_supported,
               ready_and_aligned_mounts,expected_mounts,full_battery=True):
    """A semantic command only. No key bindings, callbacks or native inputs."""
    reasons=[]
    for name,ok in [('main_camera_owned',camera_owner=='main'),('target_lock',lock_confirmed),
                    ('fresh_solution',fresh_solution),('shell_path_clear',path_clear),('maneuver_supported',exposure_supported)]:
        if ok is not True:reasons.append(name)
    ready=set(ready_and_aligned_mounts);expected=set(expected_mounts)
    if not ready or not ready<=expected or full_battery and ready!=expected:reasons.append('required_mounts_not_ready')
    return {'decision':'hold' if reasons else 'salvo_all_currently_ready_mounts','missing':reasons,
            'input_semantics':'double_left_click_when_authorized','weapon_release_authorized':False}
