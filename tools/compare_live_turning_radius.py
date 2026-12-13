"""Offline kinematic sensitivity in matched 15 s turning windows."""
from bisect import bisect_left
from pathlib import Path
import argparse,json,math,sys
import numpy as np
from wp14_forecast_audit import load_series,predict,ROOT
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.motion_dynamics import ShipMotionModel

class FullGearSensitivity:
    def __init__(self,original,modified):
        self.original=original
        self.modified=modified
        self.parameters=original.parameters
        self.kinematics=original.kinematics

    def advance(self,state,controls,dt):
        solver=self.modified if controls.telegraph==4 else self.original
        return solver.advance(state,controls,dt)

def assess(capture,models,horizon=15,steady_full_rudder=False):
    series=load_series(ROOT/'evidence/telemetry/trials'/capture/'director-training.jsonl')
    times=[r[0] for r in series];rows={k:[] for k in models}
    for i in range(0,len(series),4):
        j=bisect_left(times,times[i]+horizon-.26)
        if j>=len(series) or abs(times[j]-times[i]-horizon)>.26:continue
        window=series[i:j+1]
        if steady_full_rudder and (abs(window[0][2].rudder)!=2 or any(c!=window[0][2] for _,_,c in window)):continue
        if max(s.speed_knots for _,s,_ in window)<12 or not any(c.rudder for _,_,c in window):continue
        if any(s.obstructed for _,s,_ in window):continue
        if any(tb-ta>1.2 or abs(b.speed_knots-a.speed_knots)>3.5*(tb-ta) for (ta,a,_),(tb,b,_) in zip(window,window[1:])):continue
        t,actual,_=series[j]
        for key,model in models.items():
            s,_=predict(model,series,i,t)
            rows[key].append([1000*math.hypot(actual.x-s.x,actual.north-s.north),
                              abs((actual.heading_deg-s.heading_deg+180)%360-180),abs(actual.speed_knots-s.speed_knots)])
    return {k:dict(n=len(v),p50=np.percentile(v,50,axis=0).tolist(),p95=np.percentile(v,95,axis=0).tolist()) for k,v in rows.items() if v}
def main():
    p=argparse.ArgumentParser();p.add_argument('captures',nargs='+');p.add_argument('--output',type=Path,required=True)
    p.add_argument('--parameter',choices=('turning_radius_km','turn_drag_loss'),default='turning_radius_km')
    p.add_argument('--horizon',type=int,choices=(5,15,30,60),default=15)
    p.add_argument('--steady-full-rudder',action='store_true')
    p.add_argument('--full-gear-only',action='store_true',help='apply the candidate change only while full ahead is ordered')
    a=p.parse_args()
    base,bundle=load_shared_motion(ROOT)
    models={}
    for scale in (.97,1.,1.03):
        kin=dict(base.kinematics)
        kin[a.parameter]*=scale
        model=ShipMotionModel(base.parameters,kin)
        models[str(scale)]=FullGearSensitivity(base,model) if a.full_gear_only else model
    r={c:assess(c,models,a.horizon,a.steady_full_rudder) for c in a.captures}
    a.output.write_text(json.dumps(dict(basis=bundle['identity'],parameter=a.parameter,horizon_s=a.horizon,
        steady_full_rudder=a.steady_full_rudder,full_gear_only=a.full_gear_only,
        columns=['position_m','heading_deg','speed_knots'],rounds=r),indent=2),encoding='utf8')
    print([(k,v.get('1.0',{}).get('n')) for k,v in r.items()])
if __name__=='__main__':main()

