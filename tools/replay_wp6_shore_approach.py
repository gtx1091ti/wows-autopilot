"""Offline low-speed approach from the observed Tierra del Fuego training spawn."""
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionState,Controls
from wows_autopilot.motion_runtime import load_shared_motion


def run():
    site=json.loads((ROOT/'output/wp-reports/WP6-shore-site.json').read_bytes())
    coast=site['selected']['land_xy']
    mask=np.asarray(Image.open(ROOT/'assets/maps/13699633/22_tierra_del_fuego/minimap.png').convert('RGBA'))[:,:,3]>127
    model,_=load_shared_motion(ROOT)
    def approach(x,n,heading,hold):
        s=MotionState(x,n,heading,0,0,0,0)
        peak=0
        for i in range(800):
            t=i*.5
            s=model.advance(s,Controls(1,2 if t<hold else 0),.5)
            peak=max(peak,abs(s.speed_knots))
            row=int((.5-s.north/48)*mask.shape[0])
            col=int((.5+s.x/48)*mask.shape[1])
            if not (0<=row<mask.shape[0] and 0<=col<mask.shape[1]):
                raise ValueError('predicted position left map')
            if mask[row,col]:
                return dict(time_s=t+.5,center_xy=[s.x,s.north],coast_error_km=math.dist((s.x,s.north),coast),
                            heading=s.heading_deg,speed_kn=s.speed_knots,peak_kn=peak)
        return None
    spawn=site['spawn']
    options=[]
    for half in range(28,80):
        hold=half*.5
        hit=approach(*spawn,180,hold)
        if hit:
            options.append((hit['coast_error_km'],hold,hit))
    _,hold,nominal=min(options)
    trials=[]
    for dx in (-.05,0,.05):
        for dn in (-.05,0,.05):
            for angle in (-1,0,1):
                hit=approach(spawn[0]+dx,spawn[1]+dn,180+angle,hold)
                trials.append(dict(dx=dx,dn=dn,yaw_delta=angle,first_land_pixel=hit))
    result=dict(model='v8', hold_s=hold,step_s=.5,gear=1,initial_rudder=2,nominal=nominal,
                limits='Open-loop sensitivity only; center entering map-mask land is not contact evidence.',trials=trials)
    (ROOT/'output/wp-reports/WP6-shore-approach.json').write_text(json.dumps(result,indent=2))
    print(hold,nominal)
    found=[r['first_land_pixel'] for r in trials if r['first_land_pixel']]
    print(len(found),max(v['coast_error_km'] for v in found),max(v['time_s'] for v in found))


if __name__=='__main__':
    run()
