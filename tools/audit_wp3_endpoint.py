"""Offline WP3 estimate diagnostics; no live inputs or future samples in the candidate."""
import json,math,sys
import hashlib,importlib.util
from dataclasses import replace
from pathlib import Path
from collections import defaultdict
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.evaluate_motion_forecasts import load_history
from wows_autopilot.motion_runtime import load_shared_motion

def endpoint(t,xy,h,k):
    steps=np.diff(t)
    slopes=np.diff(xy,axis=0)/steps[:,None]
    # Unequal-spacing derivative of the backward quadratic at the newest sample.
    v=slopes[1:]+(slopes[1:]-slopes[:-1])*(steps[1:]/(steps[1:]+steps[:-1]))[:,None]
    radians=np.radians(h[2:]);forward=v[:,0]*np.sin(radians)+v[:,1]*np.cos(radians)
    return np.r_[np.nan,np.nan,np.copysign(np.linalg.norm(v,axis=1)/k,forward)]

def rmse(x):return float(np.sqrt(np.mean(np.square(x))))
def trace_audit(path,params):
    rows,observer,states,controls,programs,_,t=load_history(path,params,True)
    k=observer.parameters.km_per_second_per_knot
    xy=np.array([(s.x,s.north) for s in states]);h=np.array([s.heading_deg for s in states])
    candidate=np.array([s.speed_knots for s in states])
    archived=ROOT/'evidence/telemetry/trials/wp1b-m-20261207T031504Z/source-snapshot/wows_autopilot/heading_trial.py'
    if hashlib.sha256(archived.read_bytes()).hexdigest()!='497e6954ae9e348e254a94fce4f5fa3a89a5cc0d2d7b9f6e60233231a83f6c6a':
        raise ValueError('archived heading observer hash mismatch')
    spec=importlib.util.spec_from_file_location('wows_autopilot.wp3_baseline_heading',archived)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    _,_,old_states,_,_,_,_=load_history(path,params,True,observer_class=module.HeadingTrial)
    base=np.array([s.speed_knots for s in old_states])
    v=np.gradient(xy,t,axis=0);theta=np.radians(h);reference=np.copysign(np.linalg.norm(v,axis=1)/k,v[:,0]*np.sin(theta)+v[:,1]*np.cos(theta))
    stats={}
    for label,use in [('E5_opening',(t>=t[0]+6)&(t<=t[0]+25)),('interior',np.isfinite(candidate)&(t<t[-1]))]:
        stats[label]={}
        for name,est in [('before',base),('candidate',candidate)]:
            residual=est[use]-reference[use]
            stats[label][name]=dict(n=int(use.sum()),rmse_kn=rmse(residual),residual_variance_kn2=float(np.var(residual)))
    metrics={h:{'before':[],'candidate':[]} for h in (5,10,20,30)}
    for i in range(3,len(t)-1,4):
        if t[-1]-t[i]<5:break
        for name,initial in [('before',base[i]),('candidate',candidate[i])]:
            s=old_states[i] if name=='before' else states[i];wanted=iter(metrics);horizon=next(wanted)
            for j in range(i,len(t)-1):
                for applied,seconds in programs[j]:
                    while seconds>1e-8:
                        dt=min(.05,seconds);s=observer.controller.advance(s,applied,dt);seconds-=dt
                if t[j+1]-t[i]>=horizon:
                    metrics[horizon][name].append(1000*math.dist((s.x,s.north),xy[j+1]))
                    horizon=next(wanted,None)
                    if horizon is None:break
    return dict(source=path.as_posix(),observed_speed=stats,position_rmse_m={h:{n:dict(windows=len(x),rmse=rmse(x)) for n,x in d.items()} for h,d in metrics.items()})

if __name__=='__main__':
    params=json.loads((ROOT/'output/controlled-motion-candidate-v8.json').read_bytes())
    paths=[ROOT/r['source'] for r in json.loads((ROOT/'output/shards-component-ablation-timing-v8.json').read_bytes())['runs']]
    paths+=[ROOT/'evidence/telemetry/trials/director-training-20261206T194401Z/heading-envelope-v8.jsonl']
    report=dict(scope='Paired actual five-point and frozen heading observers. Central speed is an offline reference; identical future control receipts supplied for trajectory comparison. Anchors every four rows.',runs=[])
    for p in paths:
        report['runs'].append(trace_audit(p,params))
        print(p.name,report['runs'][-1]['observed_speed'],flush=True)
    (ROOT/'output/wp-reports/WP3-integrated-speed.json').write_text(json.dumps(report,indent=2))
