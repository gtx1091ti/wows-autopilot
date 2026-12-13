"""Screen the same shoreline transects for a low-speed, outward reverse path."""
import itertools
import json
import math
from pathlib import Path
import sys

import numpy as np
from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionState,Controls
from wows_autopilot.motion_runtime import load_shared_motion


def screen():
    model,_=load_shared_motion(ROOT)
    transects=json.loads((ROOT/'output/wp-reports/WP6-shore-transects.json').read_bytes())
    map_folder=ROOT/'evidence/telemetry/trials/island-host-smoke-20261207T003815Z'
    arena=json.loads((map_folder/'actual-map.json').read_bytes())['public_map']
    w,h=arena['widthKm'],arena['heightKm']
    mask=np.asarray(Image.open(ROOT/'assets/maps/13699633/22_tierra_del_fuego/minimap.png').convert('RGBA'))[:,:,3]>127
    obs=np.array([[c['x'],c['n'],c['radiusKm']] for c in arena['obstacles']])
    reverse=MotionState(0,0,0,0,0,0,0)
    for _ in range(20):reverse=model.advance(reverse,Controls(-1,0),.25)
    rev5=abs(reverse.north)
    options=[]
    for side in (-2,2):
        for hold in np.arange(10,65.5,.5):
            s=MotionState(0,0,180,0,0,0,0);poses=[];controls=Controls(0,0);last_rudder=-1
            for tick in range(800):
                desired=side if tick*.5<hold else 0
                if controls.telegraph==0:controls=Controls(1,0)
                elif controls.rudder!=desired and tick*.5-last_rudder>=1:
                    controls=Controls(1,controls.rudder+(1 if desired>controls.rudder else -1))
                    last_rudder=tick*.5
                s=model.advance(s,controls,.5)
                poses.append([s.x,s.north,s.heading_deg])
            poses=np.array(poses)
            arrivals=[]
            for dx,dn,yaw in itertools.product((-.05,0,.05),(-.05,0,.05),(-1,0,1)):
                a=math.radians(yaw)
                x=dx+poses[:,0]*math.cos(a)+poses[:,1]*math.sin(a)
                n=15+dn+poses[:,1]*math.cos(a)-poses[:,0]*math.sin(a)
                pixels=mask[np.clip(((.5-n/h)*mask.shape[0]).astype(int),0,mask.shape[0]-1),
                            np.clip(((.5+x/w)*mask.shape[1]).astype(int),0,mask.shape[1]-1)]
                hits=np.flatnonzero(pixels)
                if not len(hits):break
                i=hits[0];arrivals.append((x[i],n[i],poses[i,2]+yaw,(i+1)*.5))
            if len(arrivals)!=27:continue
            center=np.array(arrivals[13][:2])
            matched=sorted(transects,key=lambda v:math.dist(v['land_xy'],center))[0]
            if math.dist(matched['land_xy'],center)>.12:continue
            worst=0;exit_bound=0;verified=True
            for x,n,angle,t in arrivals:
                direction=np.array([math.sin(math.radians(angle)),math.cos(math.radians(angle))])
                for station in (-.4,-.3,-.2,-.1,0.,.05):
                    position=np.array([x,n])+direction*station
                    deltas=position+np.outer([-.28205,.28205],direction)[:,None,:]-obs[:,:2]
                    initial=np.linalg.norm(deltas,axis=2)-obs[:,2]
                    inherited=initial.min(axis=0)<.5
                    if not inherited.any():verified=False;break
                    along=deltas@direction
                    nearest=deltas-np.clip(along,0,rev5)[:,:,None]*direction
                    change=np.linalg.norm(nearest,axis=2)-obs[:,2]-initial
                    worst=min(worst,float(change[:,inherited].min()))
                    # Farthest required reverse distance on the outgoing ray.
                    perpendicular2=(deltas**2).sum(axis=2)-along**2
                    discriminant=(obs[:,2]+.5)**2-perpendicular2
                    end=along+np.sqrt(np.maximum(0,discriminant))
                    leave=max(0,float(np.where(discriminant[:,inherited]>=0,end[:,inherited],0).max()))
                    if leave>3:verified=False;break
                    near_ray=deltas-np.clip(along,0,leave)[:,:,None]*direction
                    other=(np.linalg.norm(near_ray,axis=2)-obs[:,2])[:,~inherited]
                    if other.size and other.min()<.5:verified=False;break
                    exit_bound=max(exit_bound,leave)
                if not verified:break
            if verified and worst>=-.005:
                options.append(dict(rudder=side,hold_s=hold,start=[0,15,180],nominal_xy=center.tolist(),
                    max_arrival_s=max(a[3] for a in arrivals),coast_transect=matched,worst_5s_delta_km=worst,
                    max_reverse_to_clear_km=exit_bound,arrivals=arrivals))
    options.sort(key=lambda p:(p['coast_transect']['relative_rise'],-p['worst_5s_delta_km'],p['max_reverse_to_clear_km']))
    return options,rev5


def run():
    options,rev5=screen()
    report=dict(eligible=len(options),selected=options[0] if options else None,reverse_travel_5s_km=rev5,
                scope='Centered rudder, stationary seed, 27 spawn variants × 6 contact stations; water and land from minimap only.')
    (ROOT/'output/wp-reports/WP6-reversible-shore.json').write_text(json.dumps(report,indent=2))
    print(report['eligible'],{k:v for k,v in (report['selected'] or {}).items() if k not in ('arrivals','coast_transect')})


if __name__=='__main__':run()
