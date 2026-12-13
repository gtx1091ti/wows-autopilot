"""Fit minimap-to-native lag on the first half and evaluate on the second half of each battle."""
import argparse
import json
from pathlib import Path

import numpy as np


def compare(folder):
    arena=json.loads((folder/'director-public-map.json').read_bytes())
    with (folder/'director-training.jsonl').open(encoding='utf8') as f:
        proof=next((e['calibration'] for l in f if 'map_projection_calibration_verified' in l and
                    (e:=json.loads(l)).get('kind')=='map_projection_calibration_verified' and
                    e['calibration'].get('capture_id')==folder.name and e['calibration'].get('verified')),None)
    if not proof:return dict(capture=folder.name,status='missing_calibration')
    rows=[]
    with (folder/'director-frames.jsonl').open(encoding='utf8') as f:
        for l in f:
            frame=json.loads(l);own=frame.get('own_ship') or {};uid=own.get('uiId')
            if [frame['session'],frame['battle_serial']]!=proof['context'] or uid!=proof['own_ui_id'] or not own.get('alive'):continue
            m=(frame['components']['visible_entities'].get(str(uid),{}).get('mapPosition') or {}).get('position')
            p=own.get('position')
            if m and p:rows.append((frame['game_clock'],m['x']*arena['widthKm'],-m['y']*arena['heightKm'],
                                   p['x']*proof['native_unit_km'],p['z']*proof['native_unit_km']))
    a=np.array(rows)
    if len(a)<30:return dict(capture=folder.name,status='insufficient_frames')
    t=a[:,0];world=a[:,3:5];chart=a[:,1:3]
    if not np.all(np.diff(t)>0):raise ValueError('non-monotonic pose timestamps')
    ids=np.arange(1,len(t)-1)
    ids=ids[(np.diff(t)[:-1]<=1)&(np.diff(t)[1:]<=1)&
            (np.linalg.norm(world[2:]-world[:-2],axis=1)/(t[2:]-t[:-2])>.0026854*10)]
    split=(t[0]+t[-1])/2
    train=ids[t[ids]<split-.5];test=ids[t[ids]>split+.5]
    if min(len(train),len(test))<10:return dict(capture=folder.name,status='insufficient_moving_frames')
    def delta(lag,indices):
        stamps=t[indices]-lag
        xy=np.column_stack([np.interp(stamps,t,world[:,axis]) for axis in (0,1)])
        return chart[indices]-xy
    def fit(lag):
        d=delta(lag,train);offset=np.median(d,axis=0)
        return float(np.median(np.linalg.norm(d-offset,axis=1))),offset
    # Both neighbors of each retained frame must span the entire interpolation search.
    def supported(i):return i[(t[i]-t[i-1]>=.4)&(t[i+1]-t[i]>=.4)]
    train,test=supported(train),supported(test)
    if min(len(train),len(test))<10:return dict(capture=folder.name,status='insufficient_interpolation_support')
    best=min(range(-40,41),key=lambda v:fit(v/100)[0])/100
    def score(lag):
        _,offset=fit(lag);error=1000*np.linalg.norm(delta(lag,test)-offset,axis=1)
        return dict(p50_m=float(np.median(error)),p95_m=float(np.percentile(error,95)))
    # Select using only time gaps up to the current frame. The native position
    # on test frames is used solely as the error reference.
    past=np.arange(2,len(t))
    past=past[(t[past]-t[past-1]<=1)&(t[past-1]-t[past-2]<=1)]
    velocities=(chart[past]-chart[past-2])/(t[past]-t[past-2])[:,None]
    speed=np.linalg.norm(velocities,axis=1)/.0026854
    train_mask=t[past]<split-.5
    test_mask=t[past-2]>split
    causal={}
    for label,lag in [('zero',0.),('extrapolated',.12)]:
        estimates=chart[past]+lag*velocities
        offset=np.median(estimates[train_mask]-world[past[train_mask]],axis=0)
        errors=1000*np.linalg.norm(estimates-offset-world[past],axis=1)
        causal[label]={}
        for group,mask in [('all',test_mask),('slow',test_mask&(speed<=10)),('moving',test_mask&(speed>10))]:
            if mask.any():
                causal[label][group]=dict(n=int(mask.sum()),p50_m=float(np.median(errors[mask])),p95_m=float(np.percentile(errors[mask],95)))
    displacement=[]
    last_end=-np.inf
    for i in ids:
        if t[i]<last_end:continue
        j=np.searchsorted(t,t[i]+4.74)
        if j+1>=len(t) or abs(t[j]-t[i]-5)>.26 or np.max(np.diff(t[i:j+2]))>1:continue
        native_leg=world[j]-world[i]
        def leg_error(lag):
            endpoints=t[[i,j]]+lag
            xy=np.column_stack([np.interp(endpoints,t,chart[:,axis]) for axis in (0,1)])
            return float(1000*np.linalg.norm(xy[1]-xy[0]-native_leg))
        displacement.append(dict(start=float(t[i]),end=float(t[j]),zero_m=leg_error(0),fixed_m=leg_error(.12)))
        last_end=t[j]+.12
    return dict(capture=folder.name,train=len(train),test=len(test),lag_s=best,zero=score(0),adjusted=score(best),
                fixed_lag_s=.12,fixed_pose=score(.12),five_second_legs=displacement,causal_pose=causal)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('folders',nargs='+',type=Path)
    p.add_argument('--output',type=Path,required=True);args=p.parse_args()
    rounds=[compare(f) for f in args.folders]
    args.output.write_text(json.dumps(dict(rounds=rounds,scope='Positive lag means minimap aligns with earlier native position. Translation and lag fitted on training data only. This relative lag does not measure network RTT.'),indent=2))
    for r in rounds:print({k:v for k,v in r.items() if k!='five_second_legs'})
