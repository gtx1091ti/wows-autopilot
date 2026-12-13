"""Replay a constant-gear simulation ending just after its first brake command."""
import argparse,json,sys
from dataclasses import asdict,replace
from pathlib import Path
from math import hypot
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import Controls,MotionState
from wows_autopilot.actuator_profile import motion_parameters
from wows_autopilot.heading_capture import HeadingCaptureController
from wows_autopilot.braking import braking_trajectory
from wows_autopilot.path_following import MetricRoute


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('report',type=Path);ap.add_argument('--candidate',type=Path,required=True)
    ap.add_argument('--output',type=Path,required=True);args=ap.parse_args()
    report=json.loads(args.report.read_text());history=report['history'];candidate=json.loads(args.candidate.read_text())
    p=motion_parameters(json.loads((ROOT/'output/live-motion-profile.json').read_text()),candidate)
    model=HeadingCaptureController(p,kinematics=candidate['parameters']);pk=dict(candidate['parameters'])
    pk['turning_radius_km']*=report['plant_radius_factor'];pk['turn_drag_loss']*=report['plant_drag_factor']
    plant=HeadingCaptureController(p,kinematics=pk)
    first=history[0];state=MotionState(first['x'],first['north'],first['heading'],0,0,0,0);current=Controls(0,0)
    anchor=None;validated=0
    for index,row in enumerate(history):
        if hypot(state.x-row['x'],state.north-row['north'])>1e-8 or abs(state.speed_knots-row['speed'])>1e-8 or current.rudder!=row['rudder']:
            raise ValueError('inferred legacy command sequence does not reproduce recorded simulation')
        validated+=1
        if index==len(history)-2:anchor=(state,current)
        if index==len(history)-1:break
        desired=Controls(0 if index==len(history)-2 else report['gear'],row['desired_rudder'])
        if current.telegraph!=desired.telegraph:current=Controls(current.telegraph+(1 if desired.telegraph>current.telegraph else -1),current.rudder)
        elif current.rudder!=desired.rudder:current=Controls(current.telegraph,current.rudder+(1 if desired.rudder>current.rudder else -1))
        for _ in range(5):state=plant.advance(state,current,.1)
    catalog=json.loads((Path(report['reference_catalog'])/(report['map']+'.json')).read_text())
    draft=next(r for r in catalog['routes'] if r['id']==report['route'])
    route=MetricRoute([(r['x'],r['n']) for r in draft['points_centered_km']]);goal=route.point(report['route_km'])
    def candidates(s,c,remaining=None):
        choices=[]
        for rudder in (-2,-1,0,1,2):
            holds=[2.,4.,8.,12.,18.,28.]
            if remaining is not None and rudder==report['brake_trigger']['rudder']:holds.append(remaining)
            for hold in holds:
                trace=braking_trajectory(model,s,c,rudder=rudder,rudder_hold_s=hold)
                end=trace['trace'][-1][1]
                choices.append({'rudder':rudder,'hold_s':hold,'error_m':hypot(end.x-goal[0],end.north-goal[1])*1000})
        return sorted(choices,key=lambda c:c['error_m'])[:3]
    before,old_controls=anchor;delayed=plant.advance(before,old_controls,.12)
    delayed_controls=Controls(old_controls.telegraph-1,old_controls.rudder)
    for dt in (.1,.1,.1,.08):delayed=plant.advance(delayed,delayed_controls,dt)
    remaining=report['brake_trigger']['rudder_hold_s']-.5
    result={'validated_legacy_frames':validated,'last_state':asdict(state),'last_controls':asdict(current),
            'before_first_brake':asdict(before),'controls_before_first_brake':asdict(old_controls),'goal_km':goal.tolist(),
            'legacy_instant_input_best':candidates(state,current),'legacy_with_remaining_plan':candidates(state,current,remaining),
            'paced_120ms_input_best':candidates(delayed,delayed_controls),'paced_with_remaining_plan':candidates(delayed,delayed_controls,remaining),
            'nominal_endpoint_budget_m':1000*(report['brake_trigger']['tactical_allowance_km']-report['brake_trigger']['prediction_error_reserve_km']),
            'native_inputs':0}
    args.output.write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))


if __name__=='__main__':main()
