"""Quantify future-state duplication and true spread in recorded enemy data."""
import json,sys,time,hashlib
from pathlib import Path
from datetime import datetime,timezone
from collections import Counter
from functools import lru_cache
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.enemy_motion_history import EnemyMotionHistory
from wows_autopilot.enemy_motion_inference import infer_motion
from wows_autopilot.motion_equivalence import group_equivalent_hypotheses
from wows_autopilot.enemy_propulsion import rollout
from wows_autopilot.propulsion import advance
from wows_autopilot.point_region import diameter
from tools.observe_moving_fire_control import profiles_for_schlieffen


def main():
    folder=ROOT/'evidence/telemetry/trials/moving-aim-20261204T061652224503Z'
    payload=(folder/'frames.jsonl').read_bytes();frames=[json.loads(line) for line in payload.splitlines()]
    builder=WorldBuilder();history=EnemyMotionHistory(window_seconds=4.);ship,profiles,dims=profiles_for_schlieffen()
    reviews=[]
    for frame in frames:
        world=builder.build(frame,datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc))
        target=next((s for s in world.ships if not s.own and s.alive),None)
        if target is None:continue
        history.update(world,target.entity_id)
        if world.sequence not in (100,200,340):continue
        arguments=history.inference_arguments(world,target.entity_id,profiles);inference=infer_motion(**arguments)
        grouped=group_equivalent_hypotheses(inference['compatible_hypotheses'])
        solver=lru_cache(maxsize=65536)(advance);started=time.perf_counter()
        paths=[rollout(target.metric_xz_km,h,8,propulsion_solver=solver)['path'] for h in grouped['representatives']]
        controls=Counter((h.commanded_gear,h.steering.rudder_commands[0][1]) for h in grouped['representatives'])
        review={'frame':world.sequence,'original_count':grouped['original_count'],'distinct_count':grouped['distinct_count'],
            'eight_second_forecast_runtime':time.perf_counter()-started,
            'spread_m':{str(t):diameter([p.at(t) for p in paths])*1000 for t in (1,2,4,6,8)},
            'instantaneous_speed_range_knots':[min(h.state.speed for h in grouped['representatives']),max(h.state.speed for h in grouped['representatives'])],
            'controls':[{'gear':g,'rudder':r,'count':n} for (g,r),n in sorted(controls.items())]}
        reviews.append(review);print(json.dumps({k:v for k,v in review.items() if k!='controls'}),flush=True)
    report={'source_capture':folder.name,'source_sha256':hashlib.sha256(payload).hexdigest(),'windows':reviews,
        'scope':'Exact state equivalence; every distinct future motion is retained. No live inputs.',
        'input_sent':False,'live_final_shots_verified':False}
    (ROOT/'output/motion-equivalence-review.json').write_text(json.dumps(report,indent=2))


if __name__=='__main__':main()
