"""Matched motion replays, disabling cruise snap for one telegraph notch at a time."""
import argparse
from bisect import bisect_left
import json
import math
import numpy as np

from wp14_forecast_audit import ROOT, load_series, predict
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.motion_dynamics import ShipMotionModel


class AtGear:
    def __init__(self,original,candidate,gear):
        self.original,self.candidate,self.gear=original,candidate,gear

    def advance(self,state,controls,dt):
        solver=self.candidate if controls.telegraph==self.gear else self.original
        return solver.advance(state,controls,dt)


def errors(predicted,actual):
    return [1000*math.hypot(predicted.x-actual.x,predicted.north-actual.north),
            abs((predicted.heading_deg-actual.heading_deg+180)%360-180),abs(predicted.speed_knots-actual.speed_knots)]


def audit(folder):
    identity=json.loads((folder/'director-training-summary.json').read_bytes())['motion_model_identity']
    base,bundle=load_shared_motion(folder/'source-snapshot',candidate_path=identity['candidate_path'])
    if identity!=bundle['identity']:raise ValueError('archive model mismatch')
    alternative=ShipMotionModel(base.parameters,dict(base.kinematics,allow_turn_cruise_snap=False))
    models={g:AtGear(base,alternative,g) for g in (1,2,3,4)}
    series=load_series(folder/'director-training.jsonl');times=[row[0] for row in series]
    cases=[];eligible=0
    for i in range(0,len(series),4):
        t=times[i];j=bisect_left(times,t+14.74)
        if j>=len(times) or abs(times[j]-t-15)>.26:continue
        window=series[i:j+1]
        if any(s.obstructed for _,s,_ in window) or not any(c.rudder for _,_,c in window):continue
        if any(tb-ta>1.2 or abs(b.speed_knots-a.speed_knots)>3.5*(tb-ta)
               for (ta,a,_),(tb,b,_) in zip(window,window[1:])):continue
        eligible+=1
        actual=series[j][1];original,_=predict(base,series,i,times[j])
        for gear in {c.telegraph for _,_,c in window[:-1]} & models.keys():
            new,_=predict(models[gear],series,i,times[j])
            difference=1000*math.hypot(original.x-new.x,original.north-new.north)
            if difference<.01:continue
            cases.append(dict(gear=gear,start=t,end=times[j],endpoint_shift_m=difference,
                              original=errors(original,actual),candidate=errors(new,actual)))
    return dict(capture=folder.name,eligible_windows=eligible,cases=cases)


if __name__=='__main__':
    from pathlib import Path
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('folders',nargs='+',type=Path)
    p.add_argument('--output',type=Path,required=True);args=p.parse_args()
    rounds=[audit(f) for f in args.folders];summary={}
    for g in (1,2,3,4):
        kept=[];count=0
        for r in rounds:
            last=-math.inf
            for c in r['cases']:
                if c['gear']!=g:continue
                count+=1
                if c['start']>=last:
                    kept.append(c);last=c['end']
        deltas=[np.subtract(c['candidate'],c['original']) for c in kept]
        summary[g]=dict(affected=count,disjoint=len(kept),position_improved=sum(d[0]<0 for d in deltas).item() if deltas else 0,
                        median_error_change=np.median(deltas,axis=0).tolist() if deltas else None)
    args.output.write_text(json.dumps(dict(columns=['position_m','heading_deg','speed_kn'],rounds=rounds,summary=summary,
        scope='Affected windows have at least 1 cm of model endpoint difference. The first nonoverlapping affected window per gear is kept, then the next after it ends. Recorded controls are used by both models.'),indent=2),encoding='utf8')
    print(sum(r['eligible_windows'] for r in rounds),summary)
