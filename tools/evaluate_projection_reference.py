"""Offline same-callback projection audit against a recorded raw replay.

Replay clocks are aligned on earlier map observations only. Absolute server
latency is not identifiable from this experiment. No game access or inputs.
"""
import argparse, hashlib, json, struct, sys, time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.live_replay_stream import RawPacketDecoder
from wows_autopilot.projection_geometry import reconstruct_target
from wows_autopilot.world_state import WorldBuilder


def stats(values):
    a=np.asarray(values,float)
    return {'samples':len(a),'median':float(np.median(a)),'p95':float(np.percentile(a,95)),
            'maximum':float(np.max(a))} if len(a) else {'samples':0}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--capture',required=True)
    parser.add_argument('--run-name',default='sync-fixed-reference');args=parser.parse_args()
    if any(not s or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in s)
           for s in (args.capture,args.run_name)):raise ValueError('safe evidence names required')
    folder=ROOT/'evidence/telemetry/trials'/args.capture
    files={name:folder/name for name in ('frames.jsonl','temp.wowsreplay',args.run_name+'.jsonl')}
    frames=[json.loads(s) for s in files['frames.jsonl'].read_text(encoding='utf-8').splitlines()]
    recorded=[json.loads(s) for s in files[args.run_name+'.jsonl'].read_text().splitlines()]
    builder=WorldBuilder();worlds={};raw_frames={};ui=[];entities=set()
    for f in frames:
        world=builder.build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc))
        enemy,=[s for s in world.ships if not s.own and s.alive]
        entities.add(enemy.replicated_entity_id);worlds[world.sequence]=world;raw_frames[world.sequence]=f
        if enemy.metric_xz_km:ui.append([world.game_clock,*np.array(enemy.metric_xz_km)*1000])
    if len(entities)!=1 or None in entities:raise ValueError('one bound replay entity required')
    entity,=entities;decoder=RawPacketDecoder();track=[]
    for packet in decoder.feed(files['temp.wowsreplay'].read_bytes()):
        if packet.kind==10 and len(packet.payload)==45:
            ident,_,x,y,z=struct.unpack_from('<IIfff',packet.payload)
            if ident==entity:track.append([packet.clock,x*30,z*30])
    raw=np.asarray(track);ui=np.asarray(ui)
    if len(raw)<100 or len(ui)<30 or np.any(np.diff(raw[:,0])<0):raise ValueError('insufficient ordered track')
    def interpolate(query):
        if min(query)<raw[0,0] or max(query)>raw[-1,0]:raise ValueError('clock outside recorded track')
        return np.column_stack([np.interp(query,raw[:,0],raw[:,axis]) for axis in (1,2)])
    split=len(ui)//2;train=ui[:split];cutoff=ui[split,0]
    def loss(offset):
        try:return float(np.mean(np.sum((train[:,1:]-interpolate(train[:,0]+offset))**2,axis=1)))
        except ValueError:return float('inf')
    lo=raw[0,0]-train[0,0];hi=raw[-1,0]-train[-1,0]
    coarse=min(np.arange(lo,hi,.05),key=loss)
    offset=float(min(np.arange(coarse-.06,coarse+.06,.0005),key=loss))
    results=[];rejected=Counter();solve_times=[];ranges=[];maps=[];markers=[]
    for row in recorded:
        q=row['projection'];ref=q['target_reference'];world=worlds[row['frame']];f=raw_frames[row['frame']]
        begin=time.perf_counter()
        try:result=reconstruct_target(q)
        except (ValueError,KeyError) as error:rejected[str(error)]+=1;continue
        solve_times.append(time.perf_counter()-begin)
        t=result['observed_game_clock'];truth=interpolate([t+offset])[0]
        enemy,=[s for s in world.ships if not s.own and s.alive]
        old_xy=f['components']['visible_entities'][str(enemy.entity_id)]['mapPosition']['position']
        new_xy=ref['map_position']['position']
        # Same scale and origin as the causal full-frame builder, newer map read.
        same_map=np.array(row['map_position_native'])*world.native_unit_km*1000
        same_map[0]+=(new_xy['x']-old_xy['x'])*world.map_width_km*1000
        same_map[2]-=(new_xy['y']-old_xy['y'])*world.map_height_km*1000
        position=np.array(result['position_native'])*world.native_unit_km*1000
        ranges.append(ref['distance']['distanceToShipBW']);maps.append(tuple(new_xy.values()))
        markers.append(tuple(ref['screen']['position'].values()))
        results.append({'clock':t,'held_out':bool(t>=cutoff),'position_game_m':position.tolist(),
            'heading_radians':ref['map_position']['yaw'],
            'same_callback_map_game_m':same_map.tolist(),
            'projection_error_game_m':float(np.linalg.norm(position[[0,2]]-truth)),
            'same_callback_map_error_game_m':float(np.linalg.norm(same_map[[0,2]]-truth)),
            'full_frame_map_error_game_m':float(np.linalg.norm(np.array(row['map_position_native'])[[0,2]]*world.native_unit_km*1000-truth)),
            'map_vs_projection_game_m':float(np.linalg.norm(position[[0,2]]-same_map[[0,2]])),
            'calibration_error_ui_pixels':result['calibration_error_ui_pixels'],
            'focal_ratio':result['focal_ratio_to_reported_angle'],'base_height_game_m':float(position[1])})
    held=[r for r in results if r['held_out']];times=np.array([r['clock'] for r in results])
    def changes(values):return sum(a!=b for a,b in zip(values,values[1:]))
    # Identical causal four-second motion fit for both measurement sources.
    # Predictions are generated every 0.8 s. These overlapping labels are not
    # independent trials, and neither model is selected using its future error.
    forecasts=[];next_at=cutoff
    headings=np.unwrap([r['heading_radians'] for r in results])
    for i,r in enumerate(results):
        t=r['clock'];start=times.searchsorted(t-4)
        if t<next_at or t-times[start]<3.8 or i-start<20:continue
        history_times=times[start:i+1];dt=history_times-history_times.mean();denominator=dt@dt
        omega=float(dt@headings[start:i+1]/denominator);age=t-history_times.mean()
        for source in ('position_game_m','same_callback_map_game_m'):
            history=np.array([s[source] for s in results[start:i+1]])[:,[0,2]]
            velocity=dt@history/denominator
            angle=omega*age;vx,vz=velocity
            velocity=np.array([vx*np.cos(angle)+vz*np.sin(angle),-vx*np.sin(angle)+vz*np.cos(angle)])
            for horizon in (.8,6.):
                truth=interpolate([t+horizon+offset])[0]
                for model in ('constant_velocity','constant_turn'):
                    if model=='constant_velocity' or abs(omega)<1e-5:displacement=velocity*horizon
                    else:
                        course=np.arctan2(*velocity);speed=np.linalg.norm(velocity);end=course+omega*horizon
                        displacement=speed/omega*np.array([np.cos(course)-np.cos(end),np.sin(end)-np.sin(course)])
                    error=float(np.linalg.norm(history[-1]+displacement-truth))
                    forecasts.append({'clock':t,'source':source,'horizon_s':horizon,'model':model,'error_game_m':error})
        next_at=t+.8
    forecast_metrics={str(h):{source:{model:stats([r['error_game_m'] for r in forecasts
        if r['horizon_s']==h and r['source']==source and r['model']==model])
        for model in ('constant_velocity','constant_turn')} for source in ('position_game_m','same_callback_map_game_m')}
        for h in (.8,6.)}
    report={'capture_id':args.capture,'source_sha256':{n:hashlib.sha256(p.read_bytes()).hexdigest() for n,p in files.items()},
        'raw_live_result':dict(Counter(r['state'] for r in recorded)),
        'offline_reconstructed':len(results),'offline_rejected':dict(rejected),
        'clock_alignment':{'trained_on':'first half of full-frame map observations only','offset_s':offset,
            'training_samples':len(train),'training_rmse_game_m':float(np.sqrt(loss(offset))),
            'held_out_start_game_clock':float(cutoff),'absolute_server_latency_verified':False},
        'held_out_metrics':{k:stats([r[k] for r in held]) for k in ('projection_error_game_m','same_callback_map_error_game_m',
            'full_frame_map_error_game_m','map_vs_projection_game_m','calibration_error_ui_pixels','focal_ratio','base_height_game_m')},
        'callback_intervals_s':stats(np.diff(times)),'solver_seconds':stats(solve_times),
        'consecutive_changes':{'range':changes(ranges),'map':changes(maps),'marker':changes(markers),'possible':len(results)-1},
        'causal_forecast_comparison':forecast_metrics,
        'limitations':['single target, locked binocular camera, one encounter','clock fit absorbs common client interpolation and network delay',
            'geometry verified live' if all(r['state']=='reconstructed' for r in recorded) else 'offline correction includes live-rejected samples',
            'no weapon release or hit validation'],
        'rows':results,'forecasts':forecasts,'gameplay_inputs':False,'weapon_release_authorized':False}
    report['analysis_source_sha256']={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest()
        for p in (ROOT/'wows_autopilot/projection_geometry.py',Path(__file__))}
    destination=ROOT/'output/synchronized-projection-review.json';destination.write_text(json.dumps(report,indent=2))
    (folder/'synchronized-projection-review.json').write_text(json.dumps(report,indent=2))
    print(json.dumps({k:v for k,v in report.items() if k not in ('rows','forecasts','source_sha256')},indent=2))


if __name__=='__main__':main()
