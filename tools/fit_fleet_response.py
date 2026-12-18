"""Reproduce the structural steady-state yaw and drift priors from extracted traces.

This regression uses *measured* speed and realized command history, only to
separate the lateral response. It never estimates propulsion or grades a
future prediction. Use evaluate_fleet_trials.py for closed tests of the model.
The controller applies separate shared transient corrections and bounds.
"""
import os
os.environ.setdefault('OPENBLAS_NUM_THREADS','1')
from pathlib import Path
import argparse,json,sys
import numpy as np
from scipy.ndimage import minimum_filter1d
from scipy.optimize import least_squares
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.analyze_fleet_response import datasets,response,SCALE
from wows_autopilot.ship_identity import NAPOLI,NAPOLI_B,SCHLIEFFEN,VON_ZUCKERHOFF,LATOUCHE_TREVILLE,LIBERTAD

HOLDOUT=(NAPOLI,NAPOLI_B,SCHLIEFFEN,VON_ZUCKERHOFF,LATOUCHE_TREVILLE,LIBERTAD,4179507024)


def collect(folder):
    selected=[];series=[];count=0
    for cfg,meta,sample in datasets(folder):
        try:row=response(sample,cfg)
        except ValueError:continue
        count+=1
        v,r,w=row['true_speed'],row['rudder'],row['yaw']
        h=cfg.hull;radius=h['turningRadius'];speed=h['maxSpeed']*(1+cfg.engine['speedCoef'])
        u=v/speed;reference=v*SCALE*1000/radius
        steady=(row['valid'] & (abs(r)>.98) & (minimum_filter1d(abs(r),21)>.98)
                & (minimum_filter1d(row['valid'],9)>0) & (np.sign(w)==np.sign(r))
                & (abs(w)>.25*reference) & (u<1.25))
        if not steady.any():continue
        features=np.log([h['rudderPower']/h['mass']/1.6,h['mass']/h['sideDragCoef']/38.,
                         radius/h['size'][0]/3.5,speed/34.,radius/950.])
        series.append(np.column_stack([np.full(steady.sum(),cfg.ship_id),u[steady],
                         abs(w[steady])/reference[steady],abs(row['drift'][steady]),
                         np.broadcast_to(features,(steady.sum(),5))]))
        selected.append(meta['digest'])
    data=np.concatenate(series)[::2]
    return data,selected,count


def train(points):
    ship,u,yaw,drift,A,B,C,D,R=points.T
    held=np.isin(ship,HOLDOUT)
    _,inverse,n=np.unique(ship,return_inverse=True,return_counts=True)
    weight=np.sqrt(600/np.maximum(220,n[inverse]))
    def gain(p):
        alpha,b,c,d,e,f,g,j,k,l,m,n,o,h,q=p
        low=np.minimum(1.,u/.6)**np.clip(b+c*A+d*C+o*B,.1,.95)
        peak=alpha+e*A+f*B+g*C+j*D+k*R
        drop=np.clip(l+m*A+n*C+h*D+q*B,.04,.55)
        return low*(peak-drop/(1+np.exp((.785-u)*20)))
    def slip(p):
        alpha,b,c,d,e,f,g,j,k,l,m,n,o,h,q=p
        top=np.clip(alpha+e*A+f*B+g*C+j*D+k*R,7,38)
        slope=np.clip(l+m*A+n*B+o*C,3,40)
        center=np.clip(d+c*B+q*A,.52,1.1)
        return top/(1+np.exp(np.clip((center-u)*slope,-30,30)))+b*u**h
    def fit(func,initial,truth,scale):
        prior=(.35/np.maximum(.08,np.abs(initial)) if func is gain else
               np.array([.2,.2,10,5,.5,.2,.3,.3,.3,.1,.2,.2,.2,1,10]))
        def residual(p):
            error=weight[~held]*(func(p)-truth)[~held]/scale
            return np.r_[error,(p-initial)*prior*3]
        coef=least_squares(residual,initial,max_nfev=100,loss='soft_l1').x
        errors=abs(func(coef)-truth)
        return dict(coefficients=np.round(coef,6).tolist(),**{mode:dict(n=int(valid.sum()),
            vessels=len(np.unique(ship[valid])),absolute_p50_p90=np.percentile(errors[valid],[50,90]).tolist())
            for mode,valid in [('fit',~held),('held',held)] if valid.any()})
    return dict(yaw_gain=fit(gain,[1.03,.39,-.06,-.07,.03,.02,.08,.05,.02,.1,.1,.05,-.04,.02,.01],yaw,.045),
                course_drift_deg=fit(slip,[13,2,0,.77,.5,1,1,0,0,16,0,0,0,1.,0],drift,1.))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('samples',type=Path);parser.add_argument('out',type=Path)
    args=parser.parse_args();data,selected,count=collect(args.samples)
    result=train(data)
    args.out.write_text(json.dumps(dict(available=count,contributing=len(selected),source_sha256=selected,
                         scope='steady full rudder, measured speed, offline only',**result),indent=2),encoding='utf8')
    print(result)
