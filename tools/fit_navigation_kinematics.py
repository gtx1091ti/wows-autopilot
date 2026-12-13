"""Fit a conditional yaw/course model. Measured speed/rudder remain inputs.

This is not a longitudinal-model fit or independent validation and is never
installed as the runtime model by this tool.
"""
import argparse
import hashlib
import json
from math import copysign,cos,exp,pi,sin
from pathlib import Path
import numpy as np
from scipy.optimize import least_squares


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('path',type=Path)
    parser.add_argument('--candidate',type=Path,help='evaluate frozen parameters without refitting')
    parser.add_argument('--position-source',choices=('minimap','native'),default='minimap')
    parser.add_argument('--speed-source',choices=('hud','native'),default='hud')
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    rows=[r for r in (json.loads(line) for line in args.path.read_text(encoding='utf8').splitlines()) if r['kind']=='sample']
    t=np.array([r['game_clock'] for r in rows]);t-=t[0]
    x=np.array([r['x_km'] for r in rows]);n=np.array([r['north_km'] for r in rows])
    if args.position_source=='native':
        # Same build/map experiment only: retain the initial map origin, then
        # use direct own-ship displacements rather than minimap render ticks.
        initial=next(json.loads(line) for line in args.path.read_text(encoding='utf8').splitlines() if json.loads(line)['kind']=='started')
        if initial['context'][3]!='IDS_SPACES/00_CO_OCEAN':raise ValueError('native conversion validated only for Ocean experiment')
        native=np.array([[r['native_position']['x'],r['native_position']['z']] for r in rows],dtype=float)*.03
        if not np.isfinite(native).all():raise ValueError('finite direct positions required')
        native+=np.array([x[0],n[0]])-native[0]
        if np.max(np.linalg.norm(native-np.column_stack((x,n)),axis=1))>.075:raise ValueError('native/map correspondence changed')
        x,n=native[:,0],native[:,1]
    heading=np.unwrap(np.radians([r['heading_degrees'] for r in rows]));v=np.array([r['speed_knots'] for r in rows])
    if args.speed_source=='native':
        if args.position_source!='native':raise ValueError('native speed requires native position')
        vx=np.gradient(x,t);vn=np.gradient(n,t)
        # Offline central differences include future samples. Explicitly a
        # diagnostic conditional fit, never a causal runtime estimator.
        v=np.hypot(vx,vn)/.0026854*np.where(vx*np.sin(heading)+vn*np.cos(heading)<0,-1.,1.)
    rudder=np.array([r['rudder_radians']/(pi/6) for r in rows])
    intervals=[]
    for i,total in enumerate(np.diff(t)):
        count=int(np.ceil(total/.1));dt=total/count
        intervals.append([(dt,float(v[i]+(v[i+1]-v[i])*(j+.5)/count),
                           float(rudder[i]+(rudder[i+1]-rudder[i])*(j+.5)/count)) for j in range(count)])
    def simulate(values,start=0,end=None,initial_yaw=0.):
        radius,tau,exponent,low_speed_extra,scale,lag=values
        end=len(rows) if end is None else end
        east,north,h,yaw=x[start],n[start],heading[start],initial_yaw
        result=[(east,north,h)]
        for interval in intervals[start:end-1]:
            for dt,speed,r in interval:
                power=exponent+low_speed_extra*(1-min(1,abs(speed)/34.3))
                effective=copysign(abs(r)**power,r)
                desired=speed*scale/radius*effective
                next_yaw=desired+(yaw-desired)*exp(-dt/tau)
                average=(yaw+next_yaw)*.5
                course=h+average*dt*.5-average*lag
                east+=sin(course)*speed*scale*dt;north+=cos(course)*speed*scale*dt
                h+=average*dt;yaw=next_yaw
            result.append((east,north,h))
        return np.array(result)
    truth=np.column_stack((x,n,heading));weights=np.array([.03,.03,pi/180])
    def residual(values):return ((simulate(values)-truth)/weights).ravel()
    seed=[.97,.5,1.0,.5,.0027,1.]
    names=('turning_radius_km','yaw_tau_s','rudder_exponent_at_full_speed','additional_low_speed_exponent','km_per_second_per_knot','course_lag_s')
    fit=None;candidate=None
    if args.candidate:
        candidate=json.loads(args.candidate.read_text(encoding='utf8'))
        if candidate['model']!='conditional_yaw_and_course_v1':raise ValueError('unrecognized candidate model')
        training=Path(candidate['source'])
        if training.resolve()==args.path.resolve():raise ValueError('holdout must differ from fitting data')
        def context(path):
            return next(json.loads(line)['context'] for line in path.open(encoding='utf8') if json.loads(line).get('kind')=='started')
        if context(training)==context(args.path):raise ValueError('holdout must be a separate battle context')
        values=np.array([candidate['parameters'][k] for k in names])
    else:
        fit=least_squares(residual,seed,bounds=([.6,.05,.4,0,.0024,0],[1.6,5,2,2,.0031,6]),max_nfev=100,x_scale='jac')
        values=fit.x
    predicted=simulate(values);error=predicted-truth;distance=np.linalg.norm(error[:,:2],axis=1)*1000
    base=json.loads((args.path.parent/'source-snapshot/output/live-motion-profile.json').read_text())['parameters']
    baseline=simulate([base['turning_radius_km'],base['yaw_tau'],base['rudder_exponent'],0,
                       base['km_per_second_per_knot'],base['course_lag_seconds']])-truth
    baseline_distance=np.linalg.norm(baseline[:,:2],axis=1)*1000
    result={'source':str(args.path),'model':'conditional_yaw_and_course_v1','runtime_deployed':False,'position_source':args.position_source,
        'speed_source':args.speed_source,'native_speed_difference':'offline central, uses future position' if args.speed_source=='native' else None,
        'parameters':dict(zip(names,map(float,values))),
        'formula':'effective_rudder = sign(r) * abs(r) ** (full_speed_exponent + extra * (1 - min(abs(speed)/34.3,1)))',
        'training_metrics':{'position_rmse_m':float(np.sqrt(np.mean(distance**2))),'position_max_m':float(max(distance)),
                            'position_endpoint_m':float(distance[-1]),'heading_rmse_deg':float(np.sqrt(np.mean(np.degrees(error[:,2])**2)))},
        'optimizer_success':bool(fit.success) if fit is not None else None,'evaluations':fit.nfev if fit is not None else 0,
        'baseline_under_same_measured_inputs':{'position_rmse_m':float(np.sqrt(np.mean(baseline_distance**2))),
            'heading_rmse_deg':float(np.sqrt(np.mean(np.degrees(baseline[:,2])**2)))},
        'limitations':['Measured speed and physical rudder are used throughout, so these errors exclude propulsion and actuator prediction errors.',
                      'All samples are fitting data. A separate run is required for holdout validation.',
                      'The normalization speed is specific to this observed Schlieffen loadout. No other ship validation is claimed.']}
    if args.candidate:
        result['holdout_metrics']=result.pop('training_metrics')
        result['frozen_candidate_sha256']=hashlib.sha256(args.candidate.read_bytes()).hexdigest()
        result['refitted_on_holdout']=False;result['separate_battle_context_verified']=True
        result['limitations'][1]='This is a separate battle with frozen parameters. Conditional inputs remain measured, so no complete controller validation is claimed.'
        result['per_phase']={}
        for phase in dict.fromkeys(r['phase'] for r in rows):
            indices=np.array([i for i,r in enumerate(rows) if r['phase']==phase])
            result['per_phase'][phase]={'position_rmse_m':float(np.sqrt(np.mean(distance[indices]**2))),
                'heading_rmse_deg':float(np.sqrt(np.mean(np.degrees(error[indices,2])**2)))}
        windows={}
        for horizon in (5,10,20):
            errors=[]
            for i in range(2,len(rows),4):
                j=int(np.searchsorted(t,t[i]+horizon))
                if j>=len(rows):break
                yaw=(heading[i]-heading[i-2])/(t[i]-t[i-2])
                final=simulate(values,i,j+1,yaw)[-1]-truth[j]
                errors.append((float(np.linalg.norm(final[:2])*1000),float(np.degrees(final[2]))))
            errors=np.array(errors);windows[str(horizon)]={'position_rmse_m':float(np.sqrt(np.mean(errors[:,0]**2))),
                'position_p95_m':float(np.percentile(errors[:,0],95)),'heading_rmse_deg':float(np.sqrt(np.mean(errors[:,1]**2)))}
        result['conditional_reanchored_windows']=windows
    out=args.output or args.path.with_name(args.path.stem+('-native' if args.position_source=='native' else '')+('-kinematics-holdout.json' if args.candidate else '-kinematics-fit.json'));out.write_text(json.dumps(result,indent=2),encoding='utf8')
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
