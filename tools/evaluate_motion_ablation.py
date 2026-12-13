"""Compare causal velocity fits on recorded tracks; never operate the game."""
import argparse,json,hashlib,statistics,sys
from pathlib import Path
from datetime import datetime,timezone
from collections import defaultdict
from dataclasses import replace
from bisect import bisect_left
from math import hypot,sin,cos
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.target_motion import TargetMotionEstimator,slope

def stats(values):
    values=sorted(values)
    return {'samples':len(values),'median':statistics.median(values) if values else None,
            'p95':values[int((len(values)-1)*.95)] if values else None}

def evaluate(path):
    payload=path.read_bytes();frames=[json.loads(l) for l in payload.splitlines() if l]
    builder=WorldBuilder();estimator=TargetMotionEstimator();tracks=defaultdict(list);issued=[]
    revisions=defaultdict(list);previous={};velocity_jumps=defaultdict(list)
    for frame in frames:
        world=builder.build(frame,datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc))
        estimates=estimator.update(world)
        for ship in world.ships:
            if ship.own or not ship.alive or ship.map_xy is None:continue
            key=(world.source_session,world.battle_serial,ship.entity_id)
            tracks[key].append((world.game_clock,ship.map_xy))
            if ship.entity_id not in estimates:continue
            e=estimates[ship.entity_id];rows=list(estimator.tracks[ship.entity_id])
            history=[(r[0],r[1]*world.map_width_km,r[2]*world.map_height_km,r[3]) for r in rows]
            v=(slope(history,1),slope(history,2));age=world.game_clock-statistics.mean(r[0] for r in history)
            angle=(e.turn_rate_rad_s or 0)*age
            rotated=(v[0]*cos(angle)+v[1]*sin(angle),-v[0]*sin(angle)+v[1]*cos(angle))
            variants={'existing':e,'ols_velocity':replace(e,velocity_km_s=v,selected_model='constant_velocity'),
                'turn_adjusted_velocity':replace(e,velocity_km_s=rotated,selected_model='constant_velocity'),
                'turn_adjusted_arc':replace(e,velocity_km_s=rotated,selected_model='constant_turn')}
            dimensions=(world.map_width_km,world.map_height_km)
            issued.append((key,world.game_clock,ship.map_xy,dimensions,variants))
            # Compare successive forecasts of the SAME future instant. This is
            # decision revision, not motion of the point as the horizon advances.
            if key in previous:
                clock,p0,old=previous[key];dt=world.game_clock-clock
                if 0<dt<=2:
                    actual=((ship.map_xy[0]-p0[0])*dimensions[0],-(ship.map_xy[1]-p0[1])*dimensions[1])
                    for name,estimate in variants.items():
                        a=old[name].displacement(6+dt);b=estimate.displacement(6)
                        revisions[name].append(hypot(actual[0]+b[0]-a[0],actual[1]+b[1]-a[1])*1000)
                        velocity_jumps[name].append(hypot(*(estimate.velocity_km_s[i]-old[name].velocity_km_s[i] for i in (0,1)))*1000)
            previous[key]=(world.game_clock,ship.map_xy,variants)
    errors=defaultdict(list)
    for key,clock,p0,dimensions,variants in issued:
        track=tracks[key];times=[r[0] for r in track]
        for horizon in (1,3,6):
            i=bisect_left(times,clock+horizon);start=bisect_left(times,clock)
            if i==len(track):continue
            future,p1=track[i];dt=future-clock
            if dt-horizon>.6 or any(b-a>2 for a,b in zip(times[start:i],times[start+1:i+1])):continue
            actual=((p1[0]-p0[0])*dimensions[0],-(p1[1]-p0[1])*dimensions[1])
            for name,estimate in variants.items():
                dx,dz=estimate.displacement(dt)
                errors[horizon,name].append(hypot(dx-actual[0],dz-actual[1])*1000)
    return {'source':str(path.resolve()),'source_sha256':hashlib.sha256(payload).hexdigest(),'frames':len(frames),
        'forecast_errors_game_m':[dict(horizon_seconds=k[0],variant=k[1],**stats(v)) for k,v in sorted(errors.items())],
        'same_future_instant_revision_game_m':{k:stats(v) for k,v in revisions.items()},
        'velocity_step_change_game_m_s':{k:stats(v) for k,v in velocity_jumps.items()},
        'future_data_used_for_estimation':False,'live_camera_improvement_verified':False}

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--frames',type=Path,nargs='+',required=True);p.add_argument('--output',type=Path,required=True);args=p.parse_args()
    reports=[evaluate(path) for path in args.frames]
    args.output.write_text(json.dumps(reports,indent=2),encoding='utf-8')
    for report in reports:
        print(json.dumps({k:v for k,v in report.items() if k!='forecast_errors_game_m'},indent=2))
        print(json.dumps([r for r in report['forecast_errors_game_m'] if r['horizon_seconds']==6],indent=2))
