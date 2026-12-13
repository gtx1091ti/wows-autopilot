"""Compare causal three/five point endpoint derivatives and lag relative to recorded HUD."""
import json,sys
from pathlib import Path
import numpy as np
from audit_wp3_endpoint import ROOT
from tools.evaluate_motion_forecasts import load_history

def trailing_speed(t,xy,h,k,window):
    result=np.full(len(t),np.nan)
    segment=0
    for i in range(1,len(t)):
        if t[i]-t[i-1]>1:segment=i
        start=max(segment,i-window+1)
        if i==start:continue
        delta=t[start:i+1]-t[i]
        v=np.polynomial.polynomial.polyfit(delta,xy[start:i+1]-xy[i],min(2,i-start))[1]
        angle=np.radians(h[i])
        result[i]=np.copysign(np.linalg.norm(v)/k,v[0]*np.sin(angle)+v[1]*np.cos(angle))
    return result

def measure(t,series,hud,mask):
    bound_s=5
    use=mask & np.isfinite(series) & (t>=t[0]+bound_s) & (t<=t[-1]-bound_s)
    if not np.any(use):return {'samples':0}
    shifts=np.arange(-bound_s*100,bound_s*100+1)/100.
    errors=[float(np.sqrt(np.mean((series[use]-np.interp(t[use]-delay,t,hud))**2))) for delay in shifts]
    idx=int(np.argmin(errors))
    return {'samples':int(use.sum()),'best_delay_s':float(shifts[idx]),'aligned_rmse_kn':errors[idx],
            'unshifted_rmse_kn':errors[bound_s*100],'boundary_minimum':idx in (0,len(errors)-1)}

def run(path,params):
    rows,observer,states,_,_,_,t=load_history(path,params,True)
    xy=np.array([[s.x,s.north] for s in states]);h=np.array([s.heading_deg for s in states])
    hud=np.array([r['speed_knots'] for r in rows]);dv=np.gradient(abs(hud),t)
    out={}
    for window in (3,5):
        est=trailing_speed(t,xy,h,observer.parameters.km_per_second_per_knot,window)
        out[str(window)]={label:measure(t,est,hud,mask) for label,mask in [('accelerating',dv>.1),('decelerating',dv<-.1)]}
    return dict(source=str(path.relative_to(ROOT)),fits=out)
if __name__=='__main__':
    par=json.loads((ROOT/'output/controlled-motion-candidate-v8.json').read_bytes())
    paths=[ROOT/r['source'] for r in json.loads((ROOT/'output/wp-reports/WP3-preliminary-speed.json').read_bytes())['runs']]
    out=[run(p,par) for p in paths]
    (ROOT/'output/wp-reports/WP3-three-five-HUD-lag.json').write_text(json.dumps(dict(method='Positive delay means estimate follows older HUD; 10 ms search step, HUD centered derivative used only for offline phase labelling; accelerating/decelerating defined on speed magnitude with 0.1 kn/s threshold. No runtime change.',runs=out),indent=2))
    for v in out:print(v['source'],[(n,d['accelerating']['best_delay_s'],d['decelerating']['best_delay_s']) for n,d in v['fits'].items()])
