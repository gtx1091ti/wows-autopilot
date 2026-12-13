"""Test immediate reverse against both proxy tips at uncertain first-touch positions."""
import json
import math
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import Controls,MotionState
from wows_autopilot.motion_runtime import load_shared_motion


def run():
    model,_=load_shared_motion(ROOT)
    replay=json.loads((ROOT/'output/wp-reports/WP6-shore-approach.json').read_bytes())
    source=ROOT/'evidence/telemetry/trials/island-host-smoke-20261207T003815Z/actual-map.json'
    obstacles=json.loads(source.read_bytes())['public_map']['obstacles']
    rows=[]
    for trial in replay['trials']:
        arrival=trial['first_land_pixel']
        a=math.radians(arrival['heading'])
        direction=(math.sin(a),math.cos(a))
        def distances(state):
            angle=math.radians(state.heading_deg)
            return {(i,tip):math.hypot(state.x+tip*math.sin(angle)-c['x'],state.north+tip*math.cos(angle)-c['n'])-c['radiusKm']
                    for i,c in enumerate(obstacles) for tip in (-.28205,.28205)}
        for station in [-.4,-.3,-.2,-.1,0,.05]:
            x,n=[v+station*d for v,d in zip(arrival['center_xy'],direction)]
            s=MotionState(x,n,arrival['heading'],0,0,0,0,1)
            gaps=distances(s)
            inherited={i for i,_ in gaps if min(gaps[i,-.28205],gaps[i,.28205])<.5}
            worst=0;exit_time=None
            for i in range(480):
                s=model.advance(s,Controls(0 if i<4 else -1,0),.25)
                current=distances(s)
                if i<20:
                    worst=min(worst,*[current[k]-v for k,v in gaps.items() if k[0] in inherited]) if inherited else 0
                if inherited and min(v for (idx,_),v in current.items() if idx in inherited)>=.5:
                    exit_time=(i+1)*.25;break
            rows.append(dict(dx=trial['dx'],dn=trial['dn'],yaw_delta=trial['yaw_delta'],station_km=station,
                             worst_delta_5s_km=worst,proxy_exit_s=exit_time,overlapping_obstacles=sorted(inherited)))
    result=dict(scope='Stationary seed; first second neutral then confirmed reverse. Geometry sensitivity only; contact force and actual obstruction unmeasured.',
                trials=rows,passes=sum(r['worst_delta_5s_km']>=-.005 and r['proxy_exit_s'] is not None for r in rows))
    (ROOT/'output/wp-reports/WP6-shore-exit-geometry.json').write_text(json.dumps(result,indent=2))
    print(result['passes'],len(rows),min(r['worst_delta_5s_km'] for r in rows),
          [(s,sum(r['worst_delta_5s_km']<-.005 for r in rows if r['station_km']==s)) for s in [-.4,-.3,-.2,-.1,0,.05]])


if __name__=='__main__':
    run()
