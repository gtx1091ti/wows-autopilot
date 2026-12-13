"""Chronological replay; future samples are used only to score issued predictions."""
import argparse,json,sys,hashlib,statistics
from pathlib import Path
from datetime import datetime,timezone
from bisect import bisect_left
from collections import Counter,defaultdict
from math import hypot
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.target_motion import TargetMotionEstimator,MODELS

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--frames',type=Path,default=ROOT/'evidence/telemetry/integrated-combat-frames.jsonl')
    parser.add_argument('--output',type=Path,default=ROOT/'output/target-motion-replay-evaluation.json')
    parser.add_argument('--stable-motion',action='store_true')
    args=parser.parse_args();path=args.frames;payload=path.read_bytes()
    frames=[json.loads(x) for x in payload.splitlines() if x]
    builder=WorldBuilder();estimator=TargetMotionEstimator(stable_constant_velocity=args.stable_motion,scoring_horizon=6 if args.stable_motion else 2);issued=[];tracks=defaultdict(list);selected=Counter()
    for frame in frames:
        world=builder.build(frame,datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc))
        estimates=estimator.update(world)
        for ship in world.ships:
            if ship.own or not ship.alive or ship.map_xy is None:continue
            key=(world.source_session,world.battle_serial,ship.entity_id)
            tracks[key].append((world.game_clock,ship.map_xy))
            if ship.entity_id in estimates:
                estimate=estimates[ship.entity_id];selected[estimate.selected_model]+=1
                issued.append((key,world.game_clock,ship.map_xy,(world.map_width_km,world.map_height_km),
                               ship.metric_velocity_xz_km_s,estimate))
    errors=defaultdict(list)
    for key,clock,p0,dimensions,instant,estimate in issued:
        track=tracks[key];times=[r[0] for r in track]
        for horizon in (1,3,6):
            index=bisect_left(times,clock+horizon)
            if index==len(track):continue
            future,p1=track[index];dt=future-clock
            if dt-horizon>.6:continue
            # Do not score across loss of contact or a telemetry discontinuity.
            previous=bisect_left(times,clock)
            if any(b-a>2 for a,b in zip(times[previous:index],times[previous+1:index+1])):continue
            actual=((p1[0]-p0[0])*dimensions[0],-(p1[1]-p0[1])*dimensions[1])
            if instant is not None:errors[(horizon,'single_frame_difference')].append(hypot(instant[0]*dt-actual[0],instant[1]*dt-actual[1])*1000)
            for model in (*MODELS,'causal_selection'):
                try:dx,dz=estimate.displacement(dt,None if model=='causal_selection' else model)
                except ValueError:continue
                errors[(horizon,model)].append(hypot(dx-actual[0],dz-actual[1])*1000)
    results=[]
    for (horizon,model),values in sorted(errors.items()):
        sorted_values=sorted(values);results.append({'horizon_seconds':horizon,'model':model,'samples':len(values),
            'median_error_game_m':statistics.median(values),'mean_error_game_m':statistics.mean(values),
            'p95_error_game_m':sorted_values[int((len(values)-1)*.95)]})
    report={'source':str(path),'source_sha256':hashlib.sha256(payload).hexdigest(),'frames':len(frames),
        'issued_motion_estimates':len(issued),'selected_models':dict(selected),'forecast_scores':results,
        'model_selection_uses_future_samples':False,'selection_verification_horizon_seconds':estimator.scoring_horizon,
        'stable_motion_profile':args.stable_motion,
        'live_camera_tracking_verified':False,'game_inputs_sent':0,
        'limitations':['One historical target trajectory is not fleet-wide validation.',
                       'Observed UI hull yaw rate is a coordinated-turn hypothesis for course rate.',
                       'No maneuver probability or guaranteed future motion is asserted.',
                       'Position scoring uses normalized-map displacements; absolute origin/height require separate binding.']}
    args.output.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({'selected_models':dict(selected),'scores':results},indent=2))

if __name__=='__main__':main()
