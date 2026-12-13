"""Measured maneuver diagnostics and honest uncorrected baseline comparisons."""
import argparse
from collections import defaultdict
from dataclasses import replace
import json
from math import atan2,degrees,hypot,pi,sqrt
from pathlib import Path
import sys
import numpy as np

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionParameters,MotionState,Controls,step


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('path',type=Path);args=parser.parse_args()
    raw=[json.loads(line) for line in args.path.read_text(encoding='utf8').splitlines()]
    rows=[r for r in raw if r['kind']=='sample'];initial=next(r for r in raw if r['kind']=='started')
    profile_path=args.path.parent/'source-snapshot/output/live-motion-profile.json'
    params=MotionParameters(**json.loads(profile_path.read_text())['parameters'])
    t=np.array([r['game_clock'] for r in rows]);dt=np.diff(t)
    if not np.all((dt>0)&(dt<1.5)):raise ValueError('calibration sample gaps require segmentation')
    h=np.degrees(np.unwrap(np.radians([r['heading_degrees'] for r in rows])))
    x=np.array([r['x_km'] for r in rows]);n=np.array([r['north_km'] for r in rows]);v=np.array([r['speed_knots'] for r in rows])
    rudder=np.array([r['rudder_radians']/(pi/6) for r in rows]);yaw=np.gradient(h,t)
    state=MotionState(x[0],n[0],h[0],v[0],rudder[0],0,0);states=[state]
    for i,duration in enumerate(dt):
        controls=Controls(rows[i]['telegraph'],rows[i]['rudder_command'])
        while duration>1e-8:
            tick=min(.25,duration);state=step(state,controls,params,tick);duration-=tick
        states.append(state)
    position=np.array([hypot(s.x-a,s.north-b)*1000 for s,a,b in zip(states,x,n)])
    heading=np.array([(s.heading_deg-a+180)%360-180 for s,a in zip(states,h)])
    speed=np.array([s.speed_knots-a for s,a in zip(states,v)])
    by_phase=defaultdict(list)
    for i,r in enumerate(rows):by_phase[r['phase']].append(i)
    phases=[]
    for phase,indices in by_phase.items():
        ix=np.array(indices);tail=ix[t[ix]>=t[ix[-1]]-8]
        stable=tail[(np.abs(np.gradient(rudder,t)[tail])<.01)&(np.abs(yaw[tail])>.15)]
        phases.append({'phase':phase,'samples':len(ix),'duration_s':float(t[ix[-1]]-t[ix[0]]),
            'tail_speed_median_knots':float(np.median(v[tail])),'heading_change_deg':float(h[ix[-1]]-h[ix[0]]),
            'tail_yaw_median_deg_s':float(np.median(yaw[tail])),
            'steady_rudder_fraction':float(np.median(rudder[stable])) if len(stable) else None,
            'baseline_position_rmse_m':float(np.sqrt(np.mean(position[ix]**2))),
            'baseline_heading_rmse_deg':float(np.sqrt(np.mean(heading[ix]**2))),
            'baseline_speed_rmse_knots':float(np.sqrt(np.mean(speed[ix]**2)))})
    # These use measured input states and are diagnostic estimates, not a
    # deployment-ready fit or an independent validation.
    moving=(v[1:]>4)&(v[:-1]>4)
    distance=np.hypot(np.diff(x),np.diff(n));integral=(v[1:]+v[:-1])*.5*dt
    straight=moving&(np.abs(rudder[1:])<.01)&(np.abs(yaw[1:])<.05)
    scale=float(distance[straight].sum()/integral[straight].sum())
    rates=np.abs(np.diff(rudder))/dt;active=rates[rates>.01]
    course=np.degrees(np.arctan2(x[2:]-x[:-2],n[2:]-n[:-2]))
    slip=(h[1:-1]-course+180)%360-180
    steady=(np.abs(yaw[1:-1])>.3)&(v[1:-1]>5)&(np.abs(np.gradient(rudder,t)[1:-1])<.01)
    lag=slip[steady]/yaw[1:-1][steady]
    horizons={}
    for horizon in (5,10,20,30):
        errors=[]
        for i in range(4,len(rows),4):
            j=int(np.searchsorted(t,t[i]+horizon))
            if j>=len(rows):break
            s=replace(states[i],x=x[i],north=n[i],heading_deg=float(h[i]),speed_knots=v[i],
                rudder_fraction=rudder[i],yaw_rate_deg_s=float(yaw[i]))
            for k in range(i,j):
                remaining=t[k+1]-t[k];controls=Controls(rows[k]['telegraph'],rows[k]['rudder_command'])
                while remaining>1e-8:
                    tick=min(.25,remaining);s=step(s,controls,params,tick);remaining-=tick
            errors.append((hypot(s.x-x[j],s.north-n[j])*1000,(s.heading_deg-h[j]+180)%360-180,s.speed_knots-v[j]))
        a=np.array(errors);horizons[str(horizon)]={'windows':len(a),'position_rmse_m':float(np.sqrt(np.mean(a[:,0]**2))),
            'position_p95_m':float(np.percentile(a[:,0],95)),'heading_rmse_deg':float(np.sqrt(np.mean(a[:,1]**2))),
            'speed_rmse_knots':float(np.sqrt(np.mean(a[:,2]**2)))}
    report={'source':str(args.path),'samples':len(rows),'duration_s':float(t[-1]-t[0]),
        'baseline_profile':str(profile_path),'baseline_open_loop':{'position_endpoint_m':float(position[-1]),
            'position_rmse_m':float(np.sqrt(np.mean(position**2))),'position_max_m':float(max(position)),
            'heading_rmse_deg':float(np.sqrt(np.mean(heading**2))),'speed_rmse_knots':float(np.sqrt(np.mean(speed**2)))},
        'window_predictions':horizons,'phases':phases,
        'diagnostic_estimates':{'straight_distance_km_per_knot_second':scale,'rudder_rate_fraction_per_s':float(np.median(active)),
            'steady_course_lag_median_s':float(np.median(lag)),'steady_course_lag_p10_p90_s':np.percentile(lag,[10,90]).tolist()},
        'limits':['Window predictions reanchor measured pose, speed, rudder and finite-difference yaw, but retain baseline inferred engine state.',
            'Input changes are placed at observed frame boundaries; input timestamp alignment needs a separate check.',
            'One maneuver dataset only. No fitted model was deployed; no held-out validation is claimed.']}
    output=args.path.with_name(args.path.stem+'-analysis.json');output.write_text(json.dumps(report,indent=2),encoding='utf8')
    print(json.dumps({k:v for k,v in report.items() if k not in ('phases','limits')},indent=2))


if __name__=='__main__':main()
