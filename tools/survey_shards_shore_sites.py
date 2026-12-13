"""Offline Shards site survey from the archived training spawn."""
import itertools
import json
import math
from pathlib import Path
import sys
import numpy as np
from scipy.ndimage import gaussian_filter,map_coordinates
from PIL import Image
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.control_rollout import Controls,MotionState

def main():
    rep=ROOT/'output/wp-reports'
    p=json.loads((rep/'WP3-Shards-search-binding.json').read_bytes())
    x0,n0=p['start'];arena=p['arena'];w,h=arena['widthKm'],arena['heightKm']
    img=np.asarray(Image.open(ROOT/'assets/maps/13699633/23_Shards/minimap.png').convert('RGBA'))[:,:,3]
    binding=next(x for x in json.loads((rep/'C1-field-cache-bindings.json').read_bytes()) if x['map'].endswith('23_SHARDS'))
    with np.load(ROOT/binding['field']) as cache:
        left,top=float(cache['x0']),float(cache['n0'])
        dx,dn=2*float(cache['dx']),2*float(cache['dn'])
    mask=img>127
    gradients=np.gradient(gaussian_filter(mask.astype(float),2),dn,dx)
    def image_xy(x,n):return np.stack([(top-n)/dn-.5,(x-left)/dx-.5])
    def sample(layer,x,n,order=0):return map_coordinates(layer,image_xy(x,n),order=order,mode='constant')
    model,_=load_shared_motion(ROOT)
    results=[]
    for side in (-2,2):
        for hold in np.arange(0,65,.5):
            state=MotionState(0,0,135,0,0,0,0);ctrl=Controls(0,0);last=0;poses=[]
            for t in np.arange(0,480,.5):
                rudder=side if t<hold else 0
                if not ctrl.telegraph:ctrl=Controls(1,0)
                elif ctrl.rudder!=rudder and t-last>=1:
                    ctrl=Controls(1,ctrl.rudder+(1 if rudder>ctrl.rudder else -1));last=t
                state=model.advance(state,ctrl,.5);poses.append([state.x,state.north,state.heading_deg])
            traj=np.array(poses);hits=[]
            for ex,en,ang in itertools.product((-.05,0,.05),(-.05,0,.05),(-1,0,1)):
                a=np.radians(ang);x=x0+ex+traj[:,0]*np.cos(a)+traj[:,1]*np.sin(a)
                n=n0+en+traj[:,1]*np.cos(a)-traj[:,0]*np.sin(a)
                land=np.flatnonzero(sample(mask.astype('uint8'),x,n))
                if not len(land):break
                i=land[0];hits.append((x[i],n[i],traj[i,2]+ang,(i+1)*.5))
            if len(hits)!=27:continue
            tx,tn,hd,t=hits[13]
            # The actual host checks heading-relative cross-track after 50 s.
            # Test on the approach, never enlarge the 300 m allowance.
            worst=0
            for hit,(ex,en,ang) in zip(hits,itertools.product((-.05,0,.05),(-.05,0,.05),(-1,0,1))):
                path=traj[100:int(2*hit[3])];a=np.radians(ang);heading=np.radians(path[:,2]+ang)
                x=x0+ex+path[:,0]*np.cos(a)+path[:,1]*np.sin(a)
                n=n0+en+path[:,1]*np.cos(a)-path[:,0]*np.sin(a)
                if len(path):worst=max(worst,float(np.max(np.abs((tx-x)*np.cos(heading)-(tn-n)*np.sin(heading)))))
            if worst>.30:continue
            gy,gx=[sample(layer,np.array([tx]),np.array([tn]),1)[0] for layer in gradients]
            inc=abs((hd-math.degrees(math.atan2(gx,-gy))+180)%360-180)
            results.append(dict(rudder=side,hold_s=hold,nominal_xy=[tx,tn],max_arrival_s=max(v[3] for v in hits),
                                min_arrival_s=min(v[3] for v in hits),arrival=t,incidence_deg=inc,max_cross_km=worst,arrivals=hits))
    (rep/'WP6-Shards-site-screen.json').write_text(json.dumps(results,indent=2))
    print('candidates',len(results),'oblique',sum(30<=r['incidence_deg']<=45 for r in results))
if __name__=='__main__':main()
