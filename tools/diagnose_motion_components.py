"""Offline ablations using observed future speed/rudder ONLY for diagnosis."""
import argparse,json,hashlib,sys
from dataclasses import replace
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.evaluate_motion_forecasts import load_history,pose_error
from wows_autopilot.heading_capture import signed
from wows_autopilot.control_envelope import model_source_hashes


def diagnose(path,candidate):
    rows,observer,states,controls,programs,timings,t=load_history(path,candidate,True)
    elapsed=t-t[0];speed=np.array([s.speed_knots for s in states]);rudder=np.array([s.rudder_fraction for s in states])
    measured_heading=np.degrees(np.unwrap(np.radians([s.heading_deg for s in states])))
    xy=np.array([[s.x,s.north] for s in states]);v=np.gradient(xy,t,axis=0)
    direction=np.column_stack((np.sin(np.radians(measured_heading)),np.cos(np.radians(measured_heading))))
    central_speed=np.linalg.norm(v,axis=1)/observer.parameters.km_per_second_per_knot*np.where(np.sum(v*direction,axis=1)<0,-1.,1.)
    causal_speed=speed.copy()
    for i in range(2,len(t)):
        velocity=np.array([np.polyfit(t[i-2:i+1]-t[i],xy[i-2:i+1,k],2)[1] for k in (0,1)])
        causal_speed[i]=np.linalg.norm(velocity)/observer.parameters.km_per_second_per_knot*(1 if velocity@direction[i]>=0 else -1)
    yaw=np.gradient(measured_heading,t);results=[];series={}
    for mode in ('baseline','initial_causal_endpoint','observed_speed','observed_rudder','observed_speed_rudder','central_speed','central_speed_rudder','causal_speed_rudder','central_speed_rudder_yaw'):
        for anchor in (6,8,10,12,14,16,30,80,150,330):
            i=int(np.searchsorted(elapsed,anchor));end=int(np.searchsorted(t,t[i]+30))
            if end>=len(rows):continue
            s=replace(states[i],speed_knots=float(causal_speed[i])) if mode=='initial_causal_endpoint' else states[i];trace=[]
            for j in range(i,end):
                cursor=t[j]
                for applied,remaining in programs[j]:
                    while remaining>1e-8:
                        dt=min(.05,remaining);changes={}
                        if 'speed' in mode:
                            values=central_speed if 'central' in mode else causal_speed if 'causal' in mode else speed
                            changes['speed_knots']=float(np.interp(cursor,t,values))
                        if 'rudder' in mode:changes['rudder_fraction']=float(np.interp(cursor,t,rudder))
                        if 'yaw' in mode:changes['yaw_rate_deg_s']=float(np.interp(cursor,t,yaw))
                        if changes:s=replace(s,**changes)
                        s=observer.controller.advance(s,applied,dt);cursor+=dt;remaining-=dt
                if anchor==8:trace.append({'elapsed':float(elapsed[j+1]),'speed':s.speed_knots,'heading':s.heading_deg,'rudder':s.rudder_fraction,
                    'observed_speed':states[j+1].speed_knots,'observed_heading':states[j+1].heading_deg,'observed_rudder':states[j+1].rudder_fraction})
            error=pose_error(s,states[end]);results.append({'mode':mode,'start_elapsed':float(elapsed[i]),'horizon':float(t[end]-t[i]),
                'position_error_m':float(error[0]),'heading_error_deg':float(error[1]),'longitudinal_m':float(error[3]),'lateral_m':float(error[4])})
            if trace:series[mode]=trace
    mask=(elapsed>=6)&(elapsed<=25);lags=np.linspace(0,1,101)
    lag_errors=[float(np.sqrt(np.mean((speed[mask]-np.interp(t[mask]-lag,t,central_speed))**2))) for lag in lags]
    return {'source':str(path),'source_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'results':results,'anchor_8s_series':series,
            'speed_timing_diagnostic':{'best_lag_seconds':float(lags[int(np.argmin(lag_errors))]),'aligned_rmse_knots':min(lag_errors),
                'old_current_time_rmse_knots':float(np.sqrt(np.mean((speed[mask]-central_speed[mask])**2))),
                'causal_endpoint_current_time_rmse_knots':float(np.sqrt(np.mean((causal_speed[mask]-central_speed[mask])**2)))}}


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('paths',type=Path,nargs='+');ap.add_argument('--candidate',type=Path,required=True)
    ap.add_argument('--output',type=Path,required=True);args=ap.parse_args();candidate=json.loads(args.candidate.read_text(encoding='utf8'))
    report={'candidate_sha256':hashlib.sha256(args.candidate.read_bytes()).hexdigest(),'model_code_sha256':model_source_hashes(),
            'diagnostic_future_observations_used':True,'forecast_validation_claimed':False,'native_inputs':0,
            'scope':'Component ablation only. Future observations are never available to live predictions. Conditioning is applied before each 50 ms model step.',
            'runs':[diagnose(path,candidate) for path in args.paths]}
    args.output.write_text(json.dumps(report,indent=2),encoding='utf8')
    print(json.dumps([{'source':r['source'],'anchor_8s':[x for x in r['results'] if 8<=x['start_elapsed']<9]} for r in report['runs']],indent=2))


if __name__=='__main__':main()
