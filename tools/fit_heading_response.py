"""Offline speed-sensitive angular-response fit; no game IO or deployment."""
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
from scipy.optimize import least_squares
from scipy.signal import lfilter


def load(path):
    rows=[r for r in (json.loads(s) for s in path.read_text(encoding='utf8').splitlines()) if r['kind']=='sample']
    t=np.array([r['game_clock'] for r in rows]);t-=t[0]
    xy=np.array([[r['native_position']['x'],r['native_position']['z']] for r in rows])*.03
    h=np.unwrap(np.radians([r['heading_degrees'] for r in rows]))
    velocity=np.gradient(xy,t,axis=0)
    speed=np.linalg.norm(velocity,axis=1)/.0026854*np.where(velocity[:,0]*np.sin(h)+velocity[:,1]*np.cos(h)<0,-1.,1.)
    rudder=np.array([r['rudder_radians']/(np.pi/6) for r in rows])
    return {'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'t':t,'h':np.degrees(h),'v':speed,'r':rudder}


def simulate(data,values):
    radius,tau,threshold,power,exponent=values
    t,v,r=data['t'],data['v'],data['r'];h=data['h'][0];yaw=0.;result=[h]
    for i,total in enumerate(np.diff(t)):
        count=int(np.ceil(total/.1));dt=total/count
        for j in range(count):
            u=(j+.5)/count;speed=v[i]*(1-u)+v[i+1]*u;rudder=r[i]*(1-u)+r[i+1]*u
            gain=min(1.,abs(speed)/threshold)**power
            desired=np.degrees(speed*.0026854/radius)*np.sign(rudder)*abs(rudder)**exponent*gain
            nxt=desired+(yaw-desired)*np.exp(-dt/tau)
            h+=(nxt+yaw)*.5*dt;yaw=nxt
        result.append(h)
    return np.array(result)


def metrics(data,values):
    error=simulate(data,values)-data['h'];windows={}
    for horizon in (5,10,20):
        j=np.searchsorted(data['t'],data['t']+horizon);valid=j<len(error)
        differences=error[j[valid]]-error[np.flatnonzero(valid)]
        windows[str(horizon)]={'rmse_deg':float(np.sqrt(np.mean(differences**2))),'p95_deg':float(np.percentile(abs(differences),95))}
    return {'heading_rmse_deg':float(np.sqrt(np.mean(error**2))),'endpoint_error_deg':float(error[-1]),'increment_windows':windows}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--train',type=Path,nargs='+',required=True)
    p.add_argument('--check',type=Path,nargs='+',default=[]);p.add_argument('--output',type=Path,required=True);args=p.parse_args()
    train=[load(path) for path in args.train];check=[load(path) for path in args.check]
    def residual(values):
        result=[]
        for d in train:
            error=simulate(d,values)-d['h']
            result.extend(error*.12)
            for horizon in (5,10):
                j=np.searchsorted(d['t'],d['t']+horizon);valid=j<len(error)
                result.extend(error[j[valid]]-error[np.flatnonzero(valid)])
        return result
    fit=least_squares(residual,[.97,.5,12.,.7,1.],bounds=([.7,.05,3.,.1,.6],[1.4,3.,20.,2.,1.5]),x_scale='jac',max_nfev=100)
    names=('turning_radius_km','yaw_tau_s','yaw_gain_saturation_knots','low_speed_yaw_power','rudder_exponent_at_full_speed')
    result={'model':'speed_sensitive_yaw_v2','parameters':dict(zip(names,map(float,fit.x))),
            'optimizer_success':bool(fit.success),'evaluations':fit.nfev,'runtime_deployed':False,
            'training':[{'source':d['path'],'sha256':d['sha256'],**metrics(d,fit.x)} for d in train],
            'retrospective_checks':[{'source':d['path'],'sha256':d['sha256'],**metrics(d,fit.x)} for d in check],
            'limitations':['Native speed uses offline central differences; not causal live inference.',
                          'Checks were previously inspected; a new prospective run is still required.',
                          'Propulsion, actuator travel and path displacement are not validated by angular fit.']}
    result['parameters'].update(km_per_second_per_knot=.0026854,additional_low_speed_exponent=0.,course_lag_s=2.5)
    args.output.write_text(json.dumps(result,indent=2),encoding='utf8');print(json.dumps(result,indent=2))


if __name__=='__main__':main()
