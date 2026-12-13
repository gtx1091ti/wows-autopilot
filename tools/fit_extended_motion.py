"""Fit a shared response model to recorded low/full-speed maneuvers.

Uses local scipy for estimation only; the runtime model remains stdlib-only.
"""
import json,sys
from pathlib import Path
from dataclasses import asdict,replace
from math import degrees,sqrt
import numpy as np
from scipy.optimize import least_squares
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionState,MotionParameters,Controls,step

names=['acceleration_tau','acceleration_limit_knots_s','braking_constant_knots_s',
       'braking_linear_per_second','full_rudder_speed_loss','rudder_rate_per_second',
       'yaw_tau','turning_radius_km','rudder_exponent','course_lag_seconds','km_per_second_per_knot']
initial=[2.0,1.25,.35,.025,.25,.12,1,.97,1.5,2,.0027]
lower=[.2,.4,.1,0,.1,.04,.1,.6,.5,0,.0023]
upper=[12,3,1.5,.1,.4,.5,6,1.7,3,5,.0032]
base=MotionParameters(equilibrium_knots=(-13.525,0,8.44056,17,25.5,34.3))
sources=['evidence/telemetry/north-turn-step.json','evidence/telemetry/north-full-response.json']
datasets=[]
for source in sources:
    data=json.loads((ROOT/source).read_text());rows=data['samples']
    t=np.array([r['game_clock'] for r in rows]);dt=np.diff(t)
    if np.any(dt<=0) or np.any(dt>3):raise ValueError('invalid recorded sample intervals')
    heading=np.unwrap(np.array([np.radians(r['heading_degrees']) if 'heading_degrees' in r else r['yaw'] for r in rows]))
    truth=np.array([[r['position']['x']*.03,r['position']['z']*.03,degrees(h),r['speed'],r['rudder']/(np.pi/6)] for r,h in zip(rows,heading)])
    controls=[Controls(r['telegraph'],r['rudder_command']) for r in rows]
    datasets.append((source,dt,truth,controls))

def predict(params,dataset):
    _,intervals,truth,controls=dataset
    s=MotionState(*truth[0],0);result=[list(truth[0])]
    for i,interval in enumerate(intervals):
        remaining=interval
        while remaining>1e-9:
            tick=min(.25,remaining);s=step(s,controls[i],params,tick);remaining-=tick
        result.append([s.x,s.north,s.heading_deg,s.speed_knots,s.rudder_fraction])
    result=np.array(result);result[:,2]=np.degrees(np.unwrap(np.radians(result[:,2])))
    result[:,2]+=round((truth[0,2]-result[0,2])/360)*360
    return result

def parameters(values):return replace(base,**dict(zip(names,map(float,values))))
def residual(values):
    params=parameters(values);all_errors=[]
    for ds in datasets:
        errors=(predict(params,ds)-ds[2])/np.array([.05,.05,1,1,.03])
        all_errors.extend(errors.ravel())
    return np.array(all_errors)

fit=least_squares(residual,initial,bounds=(lower,upper),max_nfev=120,x_scale='jac',diff_step=.001)
params=parameters(fit.x);metrics=[]
for ds in datasets:
    error=predict(params,ds)-ds[2];distance=np.linalg.norm(error[:,:2],axis=1)*1000
    metrics.append({'source':ds[0],'duration_seconds':float(sum(ds[1])),
                    'position_rmse_m':float(np.sqrt(np.mean(distance**2))),
                    'position_max_m':float(max(distance)),
                    'heading_rmse_degrees':float(np.sqrt(np.mean(error[:,2]**2))),
                    'speed_rmse_knots':float(np.sqrt(np.mean(error[:,3]**2)))})
result={'parameters':asdict(params),'optimizer_success':bool(fit.success),'optimizer_message':fit.message,
        'fit_evaluations':fit.nfev,'training_metrics':metrics,'sources':sources,
        'independent_full_speed_validation':False,
        'scope':'quarter-speed half-rudder plus full-telegraph left-rudder and stop; no reverse or combat validation'}
(ROOT/'output/extended-motion-fit.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result,indent=2))
