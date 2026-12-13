"""Reconstruct recorded proposals and audit their uncertainty-expanded hulls."""
import argparse,json,hashlib
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import sys
import numpy as np
from PIL import Image
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.actuator_profile import motion_parameters
from wows_autopilot.heading_trial import HeadingTrial
from wows_autopilot.control_rollout import Controls,MotionState,rollout
from wows_autopilot.braking import braking_trajectory
from wows_autopilot.braking_commitment import BrakingCommitment
from wows_autopilot.navigation_receipts import receipt_programs
from wows_autopilot.control_envelope import TrajectoryErrorEnvelope
from wows_autopilot.static_navigation_map import _land_grid
from wows_autopilot.hull_clearance import RasterHullClearance


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('path',type=Path);ap.add_argument('--envelope',type=Path,required=True)
    ap.add_argument('--output',type=Path,required=True);ap.add_argument('--stride',type=int,default=10);args=ap.parse_args()
    records=[json.loads(l) for l in args.path.read_text(encoding='utf8').splitlines()];rows=[r for r in records if r['kind']=='sample']
    binding=next(r['binding'] for r in records if r['kind']=='route_bound');folder=args.path.parent
    candidate=json.loads((folder/'frozen-candidate-kinematics.json').read_text(encoding='utf8'))
    profile=json.loads((folder/'source-snapshot/output/live-motion-profile.json').read_text(encoding='utf8'))
    observer=HeadingTrial(motion_parameters(profile,candidate),candidate['parameters']);envelope=TrajectoryErrorEnvelope(json.loads(args.envelope.read_text(encoding='utf8')),candidate)
    _,receipts=receipt_programs(records);width,height=binding['width_km'],binding['height_km']
    image=binding['visualization']['asset']['minimap']
    if hashlib.sha256(Path(image['path']).read_bytes()).hexdigest()!=image['sha256']:
        raise ValueError('recorded map image hash mismatch')
    mask=np.array(Image.open(image['path']).convert('RGBA'))[:,:,3]>0
    mask=_land_grid(mask,binding['draw_rect'],760)
    hull=RasterHullClearance(mask,width,height,length_km=binding['capsule_length_km'],beam_km=binding['capsule_beam_km'],**binding['hull_proxy_parameters'])
    audits=[]
    for index,r in enumerate(rows):
        w=SimpleNamespace(map_width_km=width,map_height_km=height,game_clock=r['game_clock'],telegraph=r['telegraph'],rudder_command=r['rudder_command'],rudder_radians=r['rudder_radians'],speed_knots=r['speed_knots'])
        own=SimpleNamespace(map_xy=r['map_xy'],native_xz=(r['native_position']['x'],r['native_position']['z']),heading_degrees=r['heading_degrees'])
        observed,current=observer.observe(w,own);state=replace(observed,x=observed.x-width/2,north=observed.north-height/2)
        review=r.get('heading_control') or {}
        if index%args.stride==0 and review.get('planned_hold_s') is not None:
            desired=Controls(**r['desired']);hold=review['planned_hold_s']
            continuation_valid=True
            if review.get('continued_braking_commitment'):
                origin=review['braking_origin'];os=MotionState(**origin['state']);oc=Controls(**origin['current'])
                whole=braking_trajectory(observer.controller,os,oc,rudder=origin['rudder'],rudder_hold_s=origin['hold_s'])['trace']
                plan=BrakingCommitment(os,oc,origin['game_clock'],whole,origin['rudder'],origin['hold_s'],binding['route_centered_km'][-1],
                    review['prediction_error_reserve_km'],review['brake_trigger']['tactical_allowance_km'],review['minimum_clearance_km'])
                checked=plan.follow(state,r['game_clock'],envelope,binding['route_centered_km'][-1],review['brake_trigger']['tactical_allowance_km'])
                continuation_valid=checked is not None and checked['desired']==desired
                trace=[(t,s) for t,s in whole if t>=origin['elapsed_s']]
            elif review.get('stopping'):
                trace=braking_trajectory(observer.controller,state,current,brake_gear=review.get('braking_mode',desired.telegraph),rudder=desired.rudder,rudder_hold_s=hold)['trace']
            else:
                horizon=review['predicted_path'][-1]['t'];program=[(desired,hold)]
                if hold<horizon:program.append((Controls(desired.telegraph,0),horizon-hold))
                trace=rollout(state,program,observer.parameters,dt=.5,initial_controls=current,feedback_period=.5,initial_input_delay=.12,step_function=observer.controller.advance)
            nominal=[];expanded=[];unsupported=[]
            for t,s in trace:
                nominal.append(hull(s));bounds=envelope.at(t,s)
                if bounds is None:unsupported.append(t)
                else:expanded.append(hull.with_uncertainty(s,bounds))
            audits.append({'sequence':r['sequence'],'elapsed':r['elapsed'],'nominal_minimum_m':min(nominal)*1000,
                           'expanded_minimum_m':min(expanded)*1000 if expanded else None,'unsupported_steps':len(unsupported),
                           'continued_commitment':bool(review.get('continued_braking_commitment')),'commitment_valid':continuation_valid,
                           'inside_empirical_envelope':continuation_valid and not unsupported and bool(expanded) and min(expanded)>=0})
        for event in receipts:
            if event['source_sequence']==r['sequence']:observer.note_control(event['at'],event['controls'])
    report={'source':str(args.path),'envelope':str(args.envelope),'stride':args.stride,'audited_proposals':len(audits),
            'inside_count':sum(r['inside_empirical_envelope'] for r in audits),'violations':[r for r in audits if not r['inside_empirical_envelope']],
            'audits':audits,'native_inputs':0,'retrospective_only':True,
            'scope':'Recorded selected proposals, conditioned on reconstructed state. Empirical pose bounds plus raster/hull proxy; not exact collision geometry or universal certification.'}
    args.output.write_text(json.dumps(report,indent=2),encoding='utf8');print(json.dumps({k:v for k,v in report.items() if k!='audits'},indent=2))


if __name__=='__main__':main()
