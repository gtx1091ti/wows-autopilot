"""Diagnose speed-dependent difference between hull heading and travel direction."""
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
from scipy.optimize import least_squares


def load(path):
    rows=[r for r in (json.loads(s) for s in path.read_text(encoding='utf8').splitlines()) if r['kind']=='sample']
    t=np.array([r['game_clock'] for r in rows]);t-=t[0]
    xy=np.array([[r['native_position']['x'],r['native_position']['z']] for r in rows])*.03
    h=np.unwrap(np.radians([r['heading_degrees'] for r in rows]));velocity=np.gradient(xy,t,axis=0)
    sign=np.where(velocity[:,0]*np.sin(h)+velocity[:,1]*np.cos(h)<0,-1.,1.)
    speed=np.linalg.norm(velocity,axis=1)/.0026854*sign;yaw=np.gradient(h,t)
    course=np.arctan2(velocity[:,0]*sign,velocity[:,1]*sign)
    slip=(h-course+np.pi)%(2*np.pi)-np.pi
    valid=(abs(speed)>3)&(abs(np.degrees(yaw))>.2);valid[:2]=False;valid[-2:]=False
    return dict(t=t,xy=xy,h=h,speed=speed,yaw=yaw,slip=slip,valid=valid,source=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def predict_slip(d,values):
    base,at30,power=values[:3];lag=base+at30*(abs(d['speed'])/30.)**power
    desired=d['yaw']*lag
    if len(values)==3:return desired
    tau=values[3];result=np.zeros(len(desired))
    for i,dt in enumerate(np.diff(d['t'])):
        average=(desired[i]+desired[i+1])*.5
        result[i+1]=average+(result[i]-average)*np.exp(-dt/tau)
    return result


def metrics(d,values):
    slip=predict_slip(d,values);course=d['h']-slip
    velocity=np.column_stack((np.sin(course),np.cos(course)))*d['speed'][:,None]*.0026854
    increments=(velocity[1:]+velocity[:-1])*.5*np.diff(d['t'])[:,None]
    predicted=np.vstack((d['xy'][0],d['xy'][0]+np.cumsum(increments,axis=0)))
    position=np.linalg.norm(predicted-d['xy'],axis=1)*1000
    angular=np.degrees(slip-d['slip'])[d['valid']]
    return {'course_rmse_deg':float(np.sqrt(np.mean(angular**2))),'position_rmse_m':float(np.sqrt(np.mean(position**2))),
            'endpoint_m':float(position[-1]),'max_m':float(position.max())}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--train',type=Path,nargs='+',required=True)
    p.add_argument('--check',type=Path,nargs='+',default=[]);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--dynamic',action='store_true');args=p.parse_args()
    train=[load(path) for path in args.train];check=[load(path) for path in args.check]
    def residual(values):
        return np.concatenate([(predict_slip(d,values)-d['slip'])[d['valid']] for d in train])
    seed=[.15,2.5,3.];lower=[0.,0.,.5];upper=[1.5,6.,5.]
    names=['course_lag_base_s','course_lag_at_30kn_s','course_lag_speed_power']
    if args.dynamic:seed+=[1.];lower+=[.05];upper+=[5.];names+=['course_slip_tau_s']
    fit=least_squares(residual,seed,bounds=(lower,upper),loss='soft_l1',f_scale=.01)
    result={'model':'speed_sensitive_course_slip_v2' if args.dynamic else 'speed_sensitive_course_lag_v1','parameters':dict(zip(names,map(float,fit.x))),
            'optimizer_success':bool(fit.success),'runtime_deployed':False,
            'formula':'course = hull_heading - slip; slip tends toward yaw_rate * (base + at30 * (abs(speed_knots)/30)**power), optionally with first-order lag',
            'training':[{'source':d['source'],'sha256':d['sha256'],'constant_2_5s':metrics(d,[2.5,0.,1.]),'candidate':metrics(d,fit.x)} for d in train],
            'retrospective_checks':[{'source':d['source'],'sha256':d['sha256'],'constant_2_5s':metrics(d,[2.5,0.,1.]),'candidate':metrics(d,fit.x)} for d in check],
            'limitations':['Measured heading, velocity and yaw are used throughout; this isolates course displacement, not a full motion prediction.',
                          'Offline central differences use future observations; not the live estimator.',
                          'Hull orientation comes from UI map yaw; physical sideslip and display timing are not independently separable.']}
    args.output.write_text(json.dumps(result,indent=2),encoding='utf8');print(json.dumps(result,indent=2))


if __name__=='__main__':main()
