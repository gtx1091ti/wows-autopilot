"""Forecast confirmed or newly submitted helm steps without supplying any later commands."""
import argparse
from bisect import bisect_right
from dataclasses import replace
import json
import math
import numpy as np
from wp14_forecast_audit import ROOT,load_series,load_shared_motion,signed


def advance(model,state,ctrl,dt):
    while dt>1e-8:
        step=min(.1,dt);state=model.advance(state,ctrl,step);dt-=step
    return state


def audit(measurement,delay):
    capture=measurement['capture'];d=ROOT/'evidence/telemetry/trials'/capture
    identity=json.loads((d/'director-training-summary.json').read_bytes())['motion_model_identity']
    model,bundle=load_shared_motion(d/'source-snapshot',candidate_path=identity['candidate_path'])
    if bundle['identity']!=identity:raise ValueError('archive model mismatch')
    series=load_series(d/'director-training.jsonl');times=[t for t,_,_ in series]
    receipts=sorted(measurement['acks'],key=lambda r:r['at'])
    output=[]
    for k,r in enumerate(receipts):
        at=r['at'];i=bisect_right(times,at)-1
        if i<0 or at-times[i]>.5:continue
        t,state,ctrl=series[i]
        if state.obstructed:continue
        if k and (receipts[k-1]['at']>=t or receipts[k-1]['ack_s'] is None or
                  receipts[k-1]['at']+receipts[k-1]['ack_s']>at):continue
        axis='telegraph' if r['axis']=='gear' else 'rudder'
        step=1 if r['key'] in ('w','e') else -1
        if getattr(ctrl,axis)+step!=r['expected']:continue
        state=advance(model,state,ctrl,at-t)
        changed=replace(ctrl,**{axis:r['expected']})
        for horizon in (1,3,5):
            j=bisect_right(times,at+horizon)
            if j>=len(times) or any(times[l+1]-times[l]>1.2 or series[l+1][1].obstructed for l in range(i,j)):continue
            # Isolate intervals where the single issued step remained the last order.
            # Future receipts and sampled state are used only to define/score the cohort.
            if k+1<len(receipts) and receipts[k+1]['at']<=times[j]:continue
            a,b=series[j-1][1],series[j][1];f=(at+horizon-times[j-1])/(times[j]-times[j-1])
            truth=(a.x+(b.x-a.x)*f,a.north+(b.north-a.north)*f,a.heading_deg+signed(b.heading_deg-a.heading_deg)*f)
            results={}
            for label,lag in [('confirmed_only',horizon),('immediate',0.),('prior_delay',delay[axis])]:
                first=min(lag,horizon)
                s=advance(model,advance(model,state,ctrl,first),changed,horizon-first)
                results[label]=[1000*math.hypot(s.x-truth[0],s.north-truth[1]),abs(signed(s.heading_deg-truth[2]))]
            output.append(dict(clock=at,horizon=horizon,axis=axis,errors=results))
    return dict(capture=capture,rows=output)


if __name__=='__main__':
    from pathlib import Path
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('measurements',type=Path,nargs='+')
    p.add_argument('--prior',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    calibration=json.loads(a.prior.read_bytes());prior=calibration['prior_capture'];delay=calibration['estimated_delay_s']
    observed=[json.loads(m.read_bytes()) for m in a.measurements]
    if any(m['capture']<=prior for m in observed):raise ValueError('prior must precede test episodes')
    rounds=[audit(m,delay) for m in observed];summary={}
    for horizon in (1,3,5):
        for axis in ('telegraph','rudder'):
            rows=[r for d in rounds for r in d['rows'] if r['horizon']==horizon and r['axis']==axis]
            if not rows:continue
            summary[f'{horizon}s/{axis}']=dict(n=len(rows),p95={k:np.percentile([r['errors'][k] for r in rows],95,axis=0).tolist() for k in rows[0]['errors']})
    a.output.write_text(json.dumps(dict(prior=prior,delay_s=delay,columns=['position_m','heading_deg'],rounds=rounds,summary=summary),indent=2))
    print(summary)
