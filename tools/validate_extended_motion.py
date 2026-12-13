"""Independent recorded-control replay; does not fit or alter parameters."""
import json,sys
from pathlib import Path
from math import hypot,degrees,atan2,pi,copysign
from dataclasses import asdict
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionState,MotionParameters,Controls,step

source=ROOT/'evidence/telemetry/north-full-right-holdout.json'
data=json.loads(source.read_text());rows=data['samples']
if data['failure'] or not data['stopped_verified']:raise ValueError('experiment did not finish normally')
t=np.array([r['game_clock'] for r in rows]);xy=np.array([[r['position']['x']*.03,r['position']['z']*.03] for r in rows])
h=np.unwrap(np.radians([r['heading_degrees'] for r in rows]));r=np.array([r['rudder']/(pi/6) for r in rows])
if np.any(np.diff(t)<=0) or np.any(np.diff(t)>2):raise ValueError('invalid replay intervals')

def validate(parameters_file):
    params=MotionParameters(**json.loads(parameters_file.read_text())['parameters'])
    def replay(start,end,physical_initial):
        left=max(0,start-4)
        velocity=hypot(*(xy[start]-xy[left]))/(t[start]-t[left]) if start>left else 0
        speed=copysign(velocity/params.km_per_second_per_knot,rows[start]['speed']) if physical_initial else rows[start]['speed']
        yaw=degrees((h[start]-h[left])/(t[start]-t[left])) if start>left else 0
        state=MotionState(*xy[start],degrees(h[start]),speed,r[start],yaw,
                          engine_history[start].engine_power if params.propulsion else None,
                          engine_history[start].engine_previous_gear if params.propulsion else 0,
                          engine_history[start].engine_downshift if params.propulsion else False);errors=[]
        for i in range(start,end):
            remaining=t[i+1]-t[i];control=Controls(rows[i]['telegraph'],rows[i]['rudder_command'])
            while remaining>1e-9:
                tick=min(.25,remaining);state=step(state,control,params,tick);remaining-=tick
            errors.append({'position_m':hypot(state.x-xy[i+1,0],state.north-xy[i+1,1])*1000,
                           'heading_degrees':abs((state.heading_deg-degrees(h[i+1])+180)%360-180),
                           'speed_knots':state.speed_knots-rows[i+1]['speed']})
        return errors
    def metrics(errors):
        return {'position_rmse_m':float(np.sqrt(np.mean([e['position_m']**2 for e in errors]))),
                'position_max_m':max(e['position_m'] for e in errors),
                'heading_max_degrees':max(e['heading_degrees'] for e in errors),
                'speed_rmse_knots':float(np.sqrt(np.mean([e['speed_knots']**2 for e in errors])))}
    engine_history=[]
    if params.propulsion:
        engine=MotionState(*xy[0],degrees(h[0]),rows[0]['speed'],r[0],0,0)
        engine_history.append(engine)
        for i in range(len(rows)-1):
            remaining=t[i+1]-t[i]
            while remaining>1e-9:
                tick=min(.25,remaining);engine=step(engine,Controls(rows[i]['telegraph'],rows[i]['rudder_command']),params,tick);remaining-=tick
            engine_history.append(engine)
    whole=metrics(replay(0,len(rows)-1,False));rolling=[]
    for start in range(0,len(rows)-2,20):
        end=int(np.searchsorted(t,t[start]+30))
        if end>=len(rows):break
        rolling.append({'start_seconds':float(t[start]-t[0]),**metrics(replay(start,end,True))})
    worst_position=max(v['position_max_m'] for v in rolling);worst_heading=max(v['heading_max_degrees'] for v in rolling)
    return {'parameters_file':str(parameters_file),'whole_sequence':whole,'rolling_30_seconds':rolling,
            'worst_30s_position_m':worst_position,'worst_30s_heading_degrees':worst_heading,
            'trial_tolerance_passed':bool(worst_position<=150 and worst_heading<=5)}

result={'source':str(source),'duration_seconds':float(t[-1]-t[0]),'samples':len(rows),
        'old':validate(ROOT/'output/motion-response-fit.json'),
        'extended':validate(ROOT/'output/extended-motion-fit.json'),
        'sourced_propulsion':validate(ROOT/'output/live-motion-profile.json'),
        'thresholds':{'position_30s_max_m':150,'heading_30s_max_degrees':5},
        'no_parameter_refit':True,'full_combat_verified':False,
        'scope':'one independent full-telegraph right-rudder and stop; peak speed below sustained maximum'}
(ROOT/'output/extended-motion-validation.json').write_text(json.dumps(result,indent=2))
print(json.dumps({k:v for k,v in result.items() if k not in ('old','extended','sourced_propulsion')} | {
    name:{k:v for k,v in result[name].items() if k!='rolling_30_seconds'} for name in ('old','extended','sourced_propulsion')},indent=2))
