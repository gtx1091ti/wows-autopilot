"""Fit response parameters to measured controls; no UI input or game calls."""
import json,sys
from pathlib import Path
from math import exp,hypot,pi,degrees
from dataclasses import asdict
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionParameters

data=json.loads((ROOT/'evidence/telemetry/north-turn-step.json').read_text())
rows=data['samples'];t=np.array([r['game_clock'] for r in rows]);v=np.array([r['speed'] for r in rows])
rudder=np.array([r['rudder']/(pi/6) for r in rows]);yaw=np.unwrap([r['yaw'] for r in rows])
dt=np.diff(t)
def speed_loss(accel,brake):
    prediction=v[0];loss=0
    for i,delta in enumerate(dt):
        target=8.440563326699941 if rows[i]['telegraph']==1 else 0
        tau=accel if target>prediction else brake
        prediction=target+(prediction-target)*exp(-delta/tau)
        loss+=(prediction-v[i+1])**2
    return loss/len(dt)
best=min((speed_loss(a,b),a,b) for a in np.arange(.5,10.1,.25) for b in np.arange(2,40.1,.5))
dist=sum(hypot(b['position']['x']-a['position']['x'],b['position']['z']-a['position']['z'])*.03 for a,b in zip(rows,rows[1:]))
integral=sum((v[:-1]+v[1:])*.5*dt)
factor=dist/integral
rates=[abs(rudder[i+1]-rudder[i])/dt[i] for i in range(len(dt)) if abs(rudder[i+1]-rudder[i])>.005]
rudder_rate=float(np.median(rates))
def yaw_loss(tau,radius):
    heading=yaw[0];rate=0;errors=[]
    for i,delta in enumerate(dt):
        desired=(v[i]+v[i+1])*.5*factor/radius*(rudder[i]+rudder[i+1])*.5
        new=desired+(rate-desired)*exp(-delta/tau)
        heading+=(rate+new)*.5*delta;rate=new;errors.append(heading-yaw[i+1])
    return sum(e*e for e in errors)/len(errors)
yb=min((yaw_loss(tau,radius),tau,radius) for tau in np.arange(.5,15.1,.5) for radius in np.arange(.4,2.01,.025))
parameters=MotionParameters(acceleration_tau=float(best[1]),braking_tau=float(best[2]),
                            km_per_second_per_knot=factor,rudder_rate_per_second=rudder_rate,
                            yaw_tau=float(yb[1]),turning_radius_km=float(yb[2]))
report={'parameters':asdict(parameters),'speed_fit_rmse_knots':best[0]**.5,
        'yaw_fit_rmse_degrees':degrees(yb[0]**.5),'samples':len(rows),
        'observed_distance_km':dist,'scope':'quarter-speed acceleration, one right half-rudder step and braking',
        'held_out_steering_verified':False,'full_speed_turning_verified':False,
        'source':'evidence/telemetry/north-turn-step.json'}
(ROOT/'output/motion-response-fit.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
