"""Causal nominal forecasts scored against later, withheld enemy positions."""
import json,sys,hashlib,statistics
from pathlib import Path
from datetime import datetime,timezone
from dataclasses import replace
from math import hypot
from bisect import bisect_left
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.enemy_motion_history import EnemyMotionHistory
from wows_autopilot.enemy_motion_inference import infer_motion
from wows_autopilot.enemy_propulsion import rollout
from wows_autopilot.target_motion import TargetMotionEstimator
from tools.observe_moving_fire_control import profiles_for_schlieffen


def main():
    folder=ROOT/'evidence/telemetry/trials/moving-aim-20261204T061652224503Z'
    payload=(folder/'frames.jsonl').read_bytes();frames=[json.loads(line) for line in payload.splitlines()]
    builder=WorldBuilder();history=EnemyMotionHistory(window_seconds=4.);motion=TargetMotionEstimator(stable_constant_velocity=True,scoring_horizon=6)
    ship,profiles,dims=profiles_for_schlieffen();jobs=[];actual=[]
    selected=(50,80,100,120,160,200,240,280,320,360,400,440)
    for frame in frames:
        world=builder.build(frame,datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc))
        estimates=motion.update(world);target=next((s for s in world.ships if not s.own and s.alive),None)
        if target is None:continue
        history.update(world,target.entity_id);actual.append((world.game_clock,target.metric_xz_km))
        if world.sequence not in selected or target.entity_id not in estimates:continue
        args=history.inference_arguments(world,target.entity_id,profiles)
        if args:jobs.append((world,args,estimates[target.entity_id]))
    times=[r[0] for r in actual];reviews=[]
    for world,args,estimate in jobs:
        inference=infer_motion(**args);compatible={h.name:h for h in inference['compatible_hypotheses']}
        if not compatible:continue
        ranked=[d for d in inference['diagnostics'] if d['name'] in compatible]
        best=compatible[ranked[0]['name']]
        def complexity(h):
            return int(':change' in h.name or ':separate' in h.name)
        # This is a labeled experimental prior, not a known probability. The
        # held-out second half evaluates it without tuning to future samples.
        regularized=compatible[min(ranked,key=lambda d:d['normalized_score']+.25*complexity(compatible[d['name']]))['name']]
        rudder=best.steering.initial_rudder_fraction
        retention=1-best.steering.parameters.full_rudder_speed_loss*abs(rudder)
        observed_turn=replace(best,steering=None,turn_drag_multiplier=1/retention**2,turn_rate_rad_s=estimate.turn_rate_rad_s or 0.)
        origin=args['observations'][-1]['position_km']
        physical={name:rollout(origin,h,6)['path'] for name,h in
            [('best_history_fit',best),('transition_penalty_025',regularized),('physics_observed_turn',observed_turn)]}
        row={'frame':world.sequence,'partition':'development' if world.sequence<=240 else 'held_out',
            'compatible_count':len(compatible),'nominal_model':best.name,'regularized_model':regularized.name,'errors_m':{}}
        for horizon in (3,6):
            t=world.game_clock+horizon;i=bisect_left(times,t)
            if not 0<i<len(actual):continue
            a,b=actual[i-1],actual[i];weight=(t-a[0])/(b[0]-a[0]);truth=tuple(a[1][j]+weight*(b[1][j]-a[1][j]) for j in (0,1))
            positions={name:path.at(horizon) for name,path in physical.items()}
            positions.update(constant_velocity=estimate.at(horizon,'constant_velocity'),constant_turn=estimate.at(horizon,'constant_turn'))
            row['errors_m'][str(horizon)]={name:hypot(point[0]-truth[0],point[1]-truth[1])*1000 for name,point in positions.items()}
        reviews.append(row);print(json.dumps({'frame':row['frame'],'partition':row['partition'],'errors_m':row['errors_m']}),flush=True)
    aggregate={}
    for partition in ('development','held_out'):
        aggregate[partition]={}
        for horizon in ('3','6'):
            group=[r['errors_m'][horizon] for r in reviews if r['partition']==partition and horizon in r['errors_m']]
            aggregate[partition][horizon]={name:{'samples':len(group),'median_error_m':statistics.median(r[name] for r in group),
                'maximum_error_m':max(r[name] for r in group)} for name in group[0]} if group else {}
    report={'source_capture':folder.name,'source_sha256':hashlib.sha256(payload).hexdigest(),'windows':reviews,'aggregate':aggregate,
        'future_positions_used_for_inference':False,'input_sent':False,'live_final_shots_verified':False,
        'limitations':['One moving bot trajectory; five held-out snapshots do not establish general accuracy.',
            'Steering profile remains an empirical same-ship approximation.','Future enemy control changes are unknown.',
            'Nominal selection is an estimate, not proof of the actual hidden state.']}
    (ROOT/'output/nominal-enemy-forecast-review.json').write_text(json.dumps(report,indent=2))


if __name__=='__main__':main()
