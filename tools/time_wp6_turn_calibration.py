"""Budget an open-water calibration using one acknowledged control step per frame."""
from dataclasses import asdict
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionState,Controls
from wows_autopilot.motion_dynamics import ShipMotionModel
from wows_autopilot.motion_runtime import load_shared_motion


def schedule():
    # Both gear-to-three transitions start with centered, stable helm.
    return [(2,0),(2,-2),(2,2),(2,0),(3,-2),(4,0),(4,2),(4,-2),(4,0),(3,2)]


def simulate(model):
    state=MotionState(0,0,0,0,0,0,0)
    current=Controls(0,0)
    result=[];clock=0;east=[];north=[]
    for gear,rudder in schedule():
        desired=Controls(gear,rudder)
        start=clock;stable=0;previous_rudder=-2
        while clock-start<150:
            if current.telegraph!=gear:
                current=Controls(current.telegraph+(1 if gear>current.telegraph else -1),current.rudder)
            elif current.rudder!=rudder and clock-previous_rudder>=1:
                current=Controls(gear,current.rudder+(1 if rudder>current.rudder else -1));previous_rudder=clock
            nxt=model.advance(state,current,.5)
            established=(current==desired and abs(nxt.rudder_fraction-rudder/2)<.025 and
                         abs(nxt.speed_knots-state.speed_knots)/.5<.05 and
                         abs(nxt.yaw_rate_deg_s-state.yaw_rate_deg_s)/.5<.05 and
                         (abs(nxt.yaw_rate_deg_s)<.12 if rudder==0 else abs(nxt.yaw_rate_deg_s)>.25))
            stable=stable+.5 if established else 0
            state=nxt;clock+=.5;east.append(state.x);north.append(state.north)
            if stable >= (40 if rudder else 5):
                break
        else:
            raise ValueError(f'plateau missing for {desired}')
        result.append(dict(start_s=start,end_s=clock,desired=asdict(desired),stable_s=stable,
                           speed_kn=state.speed_knots,yaw_deg_s=state.yaw_rate_deg_s))
    return dict(seconds=clock,stages=result,offset_x_km=[min(east),max(east)],offset_n_km=[min(north),max(north)])


if __name__=='__main__':
    base,_=load_shared_motion(ROOT)
    candidate=ShipMotionModel(base.parameters,dict(base.kinematics,turn_drag_gear_cap=True))
    report={name:simulate(model) for name,model in [('v8',base),('gear_cap',candidate)]}
    (ROOT/'output/wp-reports/WP6-turn-calibration-budget.json').write_text(json.dumps(report,indent=2))
    print([(name,r['seconds'],r['offset_x_km'],r['offset_n_km']) for name,r in report.items()])
