"""Exercise causal heading control with paced keys and a perturbed motion plant."""
import argparse,json,sys,hashlib
from dataclasses import replace
from math import pi
from pathlib import Path
from types import SimpleNamespace
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.actuator_profile import motion_parameters
from wows_autopilot.control_rollout import MotionState,Controls
from wows_autopilot.heading_trial import HeadingTrial
from wows_autopilot.motion_dynamics import ShipMotionModel


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--candidate',type=Path,required=True)
    ap.add_argument('--output',type=Path,required=True);ap.add_argument('--radius-factor',type=float,default=1.)
    ap.add_argument('--rudder-factor',type=float,default=1.);args=ap.parse_args()
    if not .9<=args.radius_factor<=1.1 or not .9<=args.rudder_factor<=1.1:raise ValueError('bounded perturbation required')
    candidate=json.loads(args.candidate.read_text(encoding='utf8'))
    p=motion_parameters(json.loads((ROOT/'output/live-motion-profile.json').read_text(encoding='utf8')),candidate)
    k=dict(candidate['parameters']);k['turning_radius_km']*=args.radius_factor
    plant=ShipMotionModel(replace(p,rudder_rate_per_second=p.rudder_rate_per_second*args.rudder_factor),k)
    trial=HeadingTrial(p,candidate['parameters'],cases=((1,180.),(4,-180.),(-1,90.)))
    state=MotionState(18,18,180,0,0,0,0);controls=Controls(0,0);failure=None;history=[];inputs=0
    for tick in range(1201):
        now=tick*.5
        world=SimpleNamespace(game_clock=now,map_width_km=36,map_height_km=36,telegraph=controls.telegraph,
            rudder_command=controls.rudder,rudder_radians=state.rudder_fraction*p.max_rudder_angle_deg*pi/180,speed_knots=state.speed_knots)
        own=SimpleNamespace(native_xz=(state.x/.03,state.north/.03),map_xy=(state.x/36,1-state.north/36),heading_degrees=state.heading_deg)
        try:
            if now<75.:
                trial.observe(world,own);phase,desired,review='heading_transit',Controls(4,0),{}
            else:phase,desired,review=trial.update(world,own)
        except RuntimeError as exc:failure=str(exc);break
        history.append({'t':now,'phase':phase,'x':state.x,'north':state.north,'heading':state.heading_deg,'speed':state.speed_knots,'rudder':state.rudder_fraction})
        if trial.index==len(trial.cases):break
        next_controls=controls
        if desired.telegraph!=controls.telegraph:next_controls=Controls(controls.telegraph+(1 if desired.telegraph>controls.telegraph else -1),controls.rudder)
        elif desired.rudder!=controls.rudder:next_controls=Controls(controls.telegraph,controls.rudder+(1 if desired.rudder>controls.rudder else -1))
        state=plant.advance(state,controls,.12)
        if next_controls!=controls:trial.note_control(now+.12,next_controls);inputs+=1
        controls=next_controls
        for dt in (.1,.1,.1,.08):state=plant.advance(state,controls,dt)
    complete=trial.index==len(trial.cases)
    if not complete and failure is None:failure='600 second active budget exhausted'
    report={'completed':complete,'failure':failure,'duration_s':now,'inputs':inputs,'cases':trial.results,
            'candidate_sha256':hashlib.sha256(args.candidate.read_bytes()).hexdigest(),
            'radius_factor':args.radius_factor,'rudder_factor':args.rudder_factor,
            'all_cases_within_heading_envelope':complete and all(abs(r['final_error_deg'])<=1 and r['peak_overshoot_deg']<=2 for r in trial.results),
            'native_inputs':0,'scope':'Offline model plant with specified perturbation; not native game validation.','history':history}
    args.output.write_text(json.dumps(report,indent=2),encoding='utf8')
    print(json.dumps({k:v for k,v in report.items() if k!='history'},indent=2))


if __name__=='__main__':main()
