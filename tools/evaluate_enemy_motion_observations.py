"""Replay real enemy positions, comparing instantaneous and interval observations."""
import copy,hashlib,json,sys,statistics
from pathlib import Path
from datetime import datetime,timezone
from math import hypot,sin,cos
from bisect import bisect_left
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.enemy_motion_history import EnemyMotionHistory
from wows_autopilot.enemy_motion_inference import infer_motion
from wows_autopilot.enemy_propulsion import rollout
from tools.observe_moving_fire_control import profiles_for_schlieffen


def main():
    folder=ROOT/'evidence/telemetry/trials/moving-aim-20261204T061652224503Z'
    payload=(folder/'frames.jsonl').read_bytes();frames=[json.loads(line) for line in payload.splitlines()]
    builder=WorldBuilder();history=EnemyMotionHistory(window_seconds=4.);ship,profiles,dims=profiles_for_schlieffen()
    jobs=[];actual=[];instant_speeds=[];interval_speeds=[]
    selected=(50,80,100,120,160,200,260,340,420)
    for frame in frames:
        world=builder.build(frame,datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc))
        target=next((s for s in world.ships if not s.own and s.alive),None)
        if target is None:continue
        if target.parameter_id!=ship['parameter_id']:raise ValueError('recording target mismatch')
        history.update(world,target.entity_id);args=history.inference_arguments(world,target.entity_id,profiles)
        actual.append((world.game_clock,target.metric_xz_km,target.heading_degrees))
        observations=history.observations(world,target.entity_id)
        raw=list(history.rows)
        if len(raw)<2:continue
        a,b=raw[-2:];dx=(b['map_xy'][0]-a['map_xy'][0])*world.map_width_km;dz=-(b['map_xy'][1]-a['map_xy'][1])*world.map_height_km
        instant=hypot(dx,dz)/(b['game_clock']-a['game_clock'])/.0026854
        if 90<=world.sequence<=117 and observations:
            instant_speeds.append(instant);interval_speeds.append(observations[-1]['speed_knots'])
        if world.sequence not in selected or args is None:continue
        old=copy.deepcopy(args);old['speed_source']='position_difference'
        by_sequence={r['sequence']:i for i,r in enumerate(raw)}
        for row in old['observations']:
            i=by_sequence[row['sequence']];a,b=raw[i-1:i+1]
            dx=(b['map_xy'][0]-a['map_xy'][0])*world.map_width_km;dz=-(b['map_xy'][1]-a['map_xy'][1])*world.map_height_km
            sign=1 if dx*sin(row['heading_radians'])+dz*cos(row['heading_radians'])>=0 else -1
            row['speed_knots']=sign*hypot(dx,dz)/(b['game_clock']-a['game_clock'])/.0026854
            row.pop('speed_window',None)
        jobs.append((world,args,old))
    reviews=[];times=[r[0] for r in actual]
    for world,args,old in jobs:
        baseline=infer_motion(**old);corrected=infer_motion(**args)
        row={'frame':world.sequence,'game_clock':world.game_clock,'instantaneous_compatible':len(baseline['compatible_hypotheses']),
             'interval_compatible':len(corrected['compatible_hypotheses']),'interval_state':corrected['state'],
             'inference_seconds':corrected['elapsed_seconds'],'best_diagnostics':corrected['diagnostics'][:2]}
        compatible=corrected['compatible_hypotheses'];future=world.game_clock+6;i=bisect_left(times,future)
        if compatible and len(compatible)<=128 and 0<i<len(actual):
            a,b=actual[i-1],actual[i];weight=(future-a[0])/(b[0]-a[0]);point=tuple(a[1][j]+weight*(b[1][j]-a[1][j]) for j in (0,1))
            endpoints=[rollout(args['observations'][-1]['position_km'],h,6)['path'].at(6) for h in compatible]
            diameter=max(hypot(a[0]-b[0],a[1]-b[1])*1000 for a in endpoints for b in endpoints)
            medoid=min(endpoints,key=lambda a:max(hypot(a[0]-b[0],a[1]-b[1]) for b in endpoints))
            row['six_second_score']={'candidate_region_diameter_m':diameter,
                'representative_error_m':hypot(medoid[0]-point[0],medoid[1]-point[1])*1000,
                'maximum_candidate_error_m':max(hypot(p[0]-point[0],p[1]-point[1])*1000 for p in endpoints),
                'enemy_future_controls_observed':False}
        reviews.append(row);print(json.dumps({k:v for k,v in row.items() if k!='best_diagnostics'}),flush=True)
    def stats(values):
        return {'mean_knots':statistics.mean(values),'std_knots':statistics.pstdev(values),'minimum_knots':min(values),'maximum_knots':max(values)}
    report={'source_capture':folder.name,'source_sha256':hashlib.sha256(payload).hexdigest(),
        'straight_interval_frames':[90,117],'raw_half_second_speed':stats(instant_speeds),'interval_speed':stats(interval_speeds),
        'windows':reviews,'scope':'Recorded visible enemy Schlieffen; controls and equipment are not directly observed.',
        'measurement_change':'Compare speed over its actual displacement interval; retain each compatible model endpoint speed.',
        'input_sent':False,'live_final_shots_verified':False}
    (ROOT/'output/enemy-motion-observation-review.json').write_text(json.dumps(report,indent=2))


if __name__=='__main__':main()
