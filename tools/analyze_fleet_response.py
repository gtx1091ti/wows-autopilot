"""Vectorized diagnostic to isolate yaw and drift from longitudinal error.

Uses realized own speed in completed replays. This is not a causal navigation
forecast. Closed-loop / causal forecast tests use the separate trial evaluator.
"""
import argparse,json,math,sys
from pathlib import Path
import numpy as np
from scipy.signal import savgol_filter
from scipy.ndimage import maximum_filter1d,minimum_filter1d
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.fleet_motion import resolve
SCALE=.0026854


def command_samples(grid,events,initial=0.):
    return np.r_[initial,events[:,1]][np.searchsorted(events[:,0],grid,side='right')]


def steering(grid,events,rate,maximum,delay=0.):
    # Solve the rate-limited actuator between successive command events.
    if len(events)==0:return np.zeros_like(grid)
    ts=events[:,0]+delay
    targets=np.clip(events[:,1]/maximum,-1,1)
    actual=np.zeros(len(ts))
    for j,d in enumerate(np.diff(ts)):
        actual[j+1]=actual[j]+max(-rate*d,min(rate*d,targets[j]-actual[j]))
    idx=np.maximum(0,np.searchsorted(ts,grid,side='right')-1)
    distance=rate*np.maximum(0,grid-ts[idx])
    return actual[idx]+np.clip(targets[idx]-actual[idx],-distance,distance)


def response(sample,config,delay=0.):
    raw=sample['pose']
    t,x,z,h=raw.T
    h=np.unwrap(h)
    clock=np.arange(t[0]+1.5,t[-1]-1.5,.2)
    if len(clock)<41:raise ValueError('short pose channel')
    q=np.searchsorted(t,clock)
    filtered=[np.interp(clock,t,w) for w in (x,z,h)]
    vx,vz,yaw=[savgol_filter(w,15,3,deriv=1,delta=.2) for w in filtered]
    course=np.arctan2(vx,vz)
    drift=np.rad2deg((filtered[2]-course+math.pi)%(2*math.pi)-math.pi)
    speed=np.hypot(vx,vz)/SCALE
    direction=np.sign(vx*np.sin(filtered[2])+vz*np.cos(filtered[2]))
    r=sample['rudder']
    spec=config.inputs()
    rudder=steering(clock,r,spec.actuator['rudder_rate_per_second'],
                    math.radians(spec.actuator['max_rudder_angle_deg']),delay)
    obs=sample['speed']
    reported=command_samples(clock,obs)/5.22
    boost=command_samples(clock,sample['boost'])
    valid=(maximum_filter1d(np.diff(t)[q-1],19)<.45)&(speed>3.)&(direction>0)&(abs(drift)<38)&(abs(reported-speed)<4)
    valid[:9]=False;valid[-9:]=False
    return dict(t=clock,x=filtered[0],z=filtered[1],h=filtered[2],yaw=yaw,rudder=rudder,
                true_speed=speed,reported=reported,drift=drift,boost=boost,valid=valid)


def summarize(d,config):
    v,y,r=d['true_speed'],d['yaw'],d['rudder']
    radius=config.inputs().turning_radius_km
    effect=y/np.maximum(v,.1)*radius/SCALE
    steady=maximum_filter1d(abs(r),21)-minimum_filter1d(abs(r),21)<.01
    f=np.sign(r)
    accepted=d['valid'] & steady & (abs(r)>.98)
    med=lambda x:round(float(np.median(x)),3) if len(x) else None
    metrics={}
    for low,high in ((3,10),(10,15),(15,20),(20,25),(25,30),(30,40),(40,55)):
        flag=accepted & (v>=low) & (v<high)
        if flag.sum()<15:continue
        metrics[low]=[int(flag.sum()),med((effect*f)[flag]),med((d['drift']*f)[flag]),
                      med((d['drift']/np.maximum(np.abs(np.degrees(y)),.2)*f)[flag])]
    return metrics


def datasets(folder):
    for meta in json.loads((folder/'summary.json').read_bytes()):
        cfg=resolve(meta['ship'],meta['modernizations']+meta['exteriors'],units=meta['units'])
        with np.load(folder/(meta['digest']+'.npz')) as z:
            yield cfg,meta,dict(z)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('dir',type=Path);a=ap.parse_args()
    groups={}
    for cfg,meta,sample in datasets(a.dir):
        try:d=response(sample,cfg)
        except ValueError:continue
        groups.setdefault(cfg.name,[cfg,[]])[1].append(d)
    for name,(cfg,ds) in groups.items():
        data={k:np.concatenate([s[k]for s in ds])for k in ds[0]}
        print(name,summarize(data,cfg))
