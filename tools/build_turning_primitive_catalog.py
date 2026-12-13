"""Offline maneuver candidates for matching a desired path to throttle/rudder.

No game input. These model trajectories require empirical and swept-hull checks
before a route planner may use them for navigation near land.
"""
import argparse
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionParameters,MotionState,Controls
from wows_autopilot.heading_capture import HeadingCaptureController,signed
from wows_autopilot.actuator_profile import motion_parameters


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--candidate',type=Path,required=True)
    parser.add_argument('--output',type=Path,default=ROOT/'output/turning-primitive-catalog.json');args=parser.parse_args()
    candidate=json.loads(args.candidate.read_text(encoding='utf8'))
    p=motion_parameters(json.loads((ROOT/'output/live-motion-profile.json').read_text(encoding='utf8')),candidate)
    maneuvers=[]
    for gear in (1,2,3,4):
        for delta in (-180.,-120.,-90.,-60.,-45.,-30.,-15.,15.,30.,45.,60.,90.,120.,180.):
            model=HeadingCaptureController(p,kinematics=candidate['parameters'])
            # The exactly-180-degree tie has one deterministic direction; keep
            # a single entry so the catalog doesn't pretend both were modeled.
            if delta==180:continue
            model.set_target(delta,0.)
            initial_speed=p.propulsion.max_forward*gear/4
            state=MotionState(0.,0.,0.,initial_speed,0.,0.,p.propulsion.power_forward*(gear/4)**2,gear)
            applied=Controls(gear,0);trace=[];quiet_since=None;done=False
            for tick in range(3001):
                now=tick*.1
                if tick%5==0:
                    choice=model.update(state,applied,now);wanted=choice['rudder_command']
                    if wanted!=applied.rudder:applied=Controls(gear,applied.rudder+(1 if wanted>applied.rudder else -1))
                    trace.append({'t':round(now,2),'x':state.x,'north':state.north,'heading':state.heading_deg,
                                  'speed_knots':state.speed_knots,'physical_rudder':state.rudder_fraction,
                                  'rudder_command':applied.rudder,'phase':choice['phase']})
                    if choice['settled']:
                        if quiet_since is None:quiet_since=now
                        if now-quiet_since>=2:done=True;break
                    else:quiet_since=None
                state=model.advance(state,applied,.1)
            maneuvers.append({'gear':gear,'initial_speed_knots':initial_speed,'relative_heading_deg':delta,
                'model_settled':done,'duration_s':now,'endpoint_km':[state.x,state.north],
                'final_heading_error_deg':signed(delta-state.heading_deg),'trajectory':trace,
                'execute':False,'swept_hull_checked':False,'independently_validated':False})
    result={'model':'predictive_heading_capture_primitives_v1','candidate_sha256':hashlib.sha256(args.candidate.read_bytes()).hexdigest(),
            'source_candidate':str(args.candidate),'ship':'PGSB210_Schlieffen','build':'13699633',
            'purpose':'Compare reachable endpoints, headings and times before choosing speed and helm for a route segment.',
            'limitations':['Steady initial propulsion, neutral rudder and zero yaw only.',
                          'No terrain, current crop or hull footprint checked.',
                          'Forward simulated results are not measured paths or guaranteed minimum-time maneuvers.',
                          'Candidate position drift remains unresolved; catalog is not authorized for live path execution.'],
            'maneuvers':maneuvers,'native_inputs':0}
    args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(result,separators=(',',':')),encoding='utf8')
    print(json.dumps({'output':str(args.output),'cases':len(maneuvers),'model_settled':sum(m['model_settled'] for m in maneuvers),'execute':False}))


if __name__=='__main__':main()
