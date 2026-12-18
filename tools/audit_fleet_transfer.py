"""Separate steering from propulsion in archives without a reliable telegraph.

Only measured speed is supplied throughout a replay window. Rudder angle
is propagated from its command history and the selected module's travel time.
These results must not be described as free-running full-motion forecasts.
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path
import sys
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.analyze_fleet_response import datasets,response,SCALE
from wows_autopilot.fleet_response import generalized
from wows_autopilot.fleet_motion import prior


def windows(sample,cfg,horizon=15):
    d=response(sample,cfg)
    t,x,z,heading=d['t'],d['x'],d['z'],d['h']
    count=round(horizon/.2)
    # One start every three seconds. Entire window must have usable pose,
    # sign, positive speed and consistent replicated vs derivative speeds.
    starts=np.arange(10,len(t)-count-1,15)
    valid=np.logical_and.reduce([d['valid'][starts+j] for j in range(count+1)])
    steer=np.maximum.reduce([np.abs(d['rudder'][starts+j]) for j in range(count+1)])
    starts=starts[valid & (steer>=.25)]
    if not len(starts):return None
    ends=starts+count
    def integrate(model):
        k=model.kinematics;shape=k.get('fleet_response')
        yaw=d['yaw'][starts].copy()
        drift=np.deg2rad(d['drift'][starts])
        h=heading[starts].copy()
        dx=np.zeros_like(h);dn=dx.copy()
        for j in range(count):
            v=(d['true_speed'][starts+j]+d['true_speed'][starts+j+1])*.5
            r=(d['rudder'][starts+j]+d['rudder'][starts+j+1])*.5
            target=v*SCALE/k['turning_radius_km']*r
            next_drift=np.zeros_like(yaw)
            if shape:
                u=np.minimum(1.6,v/shape['reference_speed'])
                target*=np.minimum(1.,u/.6)**shape['low_power']*(shape['peak']-shape['drop']/(1+np.exp((.785-u)*20)))
                target*=1+(1-abs(r))*(shape['partial_gain']+.13/(1+np.exp((.69-u)*19)))
                angle=shape['drift_deg']/(1+np.exp((shape['drift_center']-u)*shape['drift_slope']))+3.065104*u**1.016968
                a=shape['transient']
                drift_limit=np.radians(angle)*np.minimum(1,u/.25)*(1+.0284*a)
                target*=1.-a*(.0802*(1-abs(r))+.0461/(1+np.exp((.81-u)*20)))
                target+=v*SCALE/k['turning_radius_km']*shape['feedback']*np.clip(r-drift/np.maximum(.05,drift_limit),-.6,.6)*np.minimum(1.,u/.68)
                goal=drift_limit*r
                next_drift=goal+(drift-goal)*np.exp(-.2/k['course_slip_tau_s'])
            after=target+(yaw-target)*np.exp(-.2/k['yaw_tau_s'])
            mid=h+.05*(yaw+after)-(.5*(drift+next_drift) if shape else 0.)
            dx+=v*SCALE*.2*np.sin(mid);dn+=v*SCALE*.2*np.cos(mid)
            h+=.1*(yaw+after);yaw=after;drift=next_drift
        delta=np.degrees(h-heading[ends])
        distance=1000*np.hypot(x[ends]-x[starts]-dx,z[ends]-z[starts]-dn)
        return np.column_stack([abs((delta+180)%360-180),distance])
    return np.column_stack([integrate(prior(cfg)[0]),integrate(generalized(cfg)[0])])


def audit(source):
    samples=defaultdict(list);hulls=set()
    for c,meta,data in datasets(source):
        try:result=windows(data,c)
        except ValueError as error:
            if str(error)=='short pose channel':continue
            raise
        if result is None:continue
        hulls.add(c.ship_id)
        for key in ('all',c.kind,c.name,meta['build']+'/'+c.kind):
            samples[key].append(result)
    receipt={}
    for group,runs in sorted(samples.items()):
        z=np.vstack(runs)
        receipt[group]={'runs':len(runs),'windows':len(z)}
        for i,role in enumerate(('resource','fleet')):
            pct=np.percentile(z[:,2*i:2*i+2],[50,90],axis=0)
            receipt[group][role]=dict(yaw_deg=pct[:,0].round(3).tolist(),distance_m=pct[:,1].round(2).tolist())
    return dict(hulls=len(hulls),horizon_s=15,
                scope='Measured future speed and known rudder changes. Steering isolation only. Percentiles 50, 90.',
                groups=receipt)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path);parser.add_argument('out',type=Path)
    args=parser.parse_args()
    result=audit(args.source)
    args.out.write_text(json.dumps(result,indent=2),encoding='utf8')
    print('hulls',result['hulls'])
    for name in ('all','Battleship','Cruiser','Destroyer','PFSD110_Kleber','PISC510_Napoli'):
        print(name,result['groups'].get(name))
