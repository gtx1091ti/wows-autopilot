"""Cross-ship input and integration checks using stock configurations, without gameplay."""
import argparse
from dataclasses import asdict
import hashlib,json,math,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.build_tactical_catalog import component_names
from wows_autopilot.motion_runtime import resource_motion
from wows_autopilot.control_rollout import MotionState,Controls


def compare(path):
    payload=path.read_bytes()
    r=json.loads(payload)
    selections=[component_names(r['raw_ship'],kind) for kind in ('hull','engine')]
    if any(len(s)!=1 for s in selections):return dict(name=r['parameter_name'],state='variant_required')
    model,bundle=resource_motion(r,selections[0][0],selections[1][0])
    state=MotionState(0.,0.,0.,0.,0.,0.,0.)
    program=[(4,2,10),(4,0,8),(3,-2,12),(2,1,6),(0,0,12),(-1,-1,12),(4,2,13)]
    ticks=[(g,rudder,.25) for g,rudder,seconds in program for _ in range(seconds*4)]
    case=dict(id='open-turn-countersteer-brake-reverse-restart',initial=asdict(state),ticks=ticks)
    out=subprocess.check_output(['node','tools/check_shared_motion.cjs'],cwd=ROOT,input=json.dumps(dict(bundle=bundle,cases=[case])).encode())
    traces=json.loads(out)[0]
    worst=0.;clock=0.;endpoints=[]
    for i,(gear,rudder,dt) in enumerate(ticks):
        state=model.advance(state,Controls(gear,rudder),dt)
        clock+=dt
        for label in ('trace','board_trace'):
            point=traces[label][i]
            for k in ('x','north','heading_deg','speed_knots','yaw_rate_deg_s','rudder_fraction','turn_drag_fraction','engine_power'):
                delta=abs(point[k]-getattr(state,k))
                if not math.isfinite(delta) or delta>1e-8:raise ValueError((path,i,label,k,delta))
                worst=max(worst,delta)
        if i+1==len(ticks) or ticks[i+1]!=ticks[i]:
            endpoints.append(dict(t=clock,gear=gear,rudder=rudder,x=state.x,n=state.north,
                heading=state.heading_deg,speed=state.speed_knots,actual_rudder=state.rudder_fraction))
    return dict(name=r['parameter_name'],identity=model.identity,source_sha256=hashlib.sha256(payload).hexdigest(),
        radius_km=model.parameters.turning_radius_km,center_to_full_s=1/model.parameters.rudder_rate_per_second,
        max_forward=model.parameters.propulsion.max_forward,dimensions_m=bundle['hullDimensionsM'],
        endpoints=endpoints,steps=len(ticks),max_numeric_difference=worst)


if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--output',type=Path,required=True)
    args=ap.parse_args()
    data=[compare(path) for path in sorted((ROOT/'assets/parameters/13699633').glob('P*.json'))]
    args.output.write_text(json.dumps(dict(ships=data,scope='Offline integration parity only. No cross-ship accuracy claim.'),indent=2))
    for v in data:print(v['name'],v.get('steps'),v.get('max_numeric_difference'))

