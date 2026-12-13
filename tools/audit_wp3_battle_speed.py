"""WP3 paired, post-hoc 30-second constant-control analysis of three battle records."""
import bisect,json,math,sys,importlib.util,hashlib
from collections import defaultdict
from dataclasses import replace
from datetime import datetime,timezone
from pathlib import Path
from statistics import median
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder,component_rows
from wows_autopilot.motion_observer import MotionObserver
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.control_rollout import rollout
from wows_autopilot.static_map_dimensions import load_default_static_maps

def comparison(capture,pooled,turn_windows=None,*,candidate_model=None):
    folder=ROOT/'evidence/telemetry/trials'/capture
    model,_=load_shared_motion(ROOT)
    arena=json.loads((folder/'director-public-map.json').read_bytes());width,height=arena['widthKm'],arena['heightKm']
    evaluated=candidate_model or model
    obs=MotionObserver(evaluated.parameters,width,height,allow_moving_start=True,dynamics=evaluated)
    baseline=ROOT/'evidence/telemetry/trials/wp1b-m-20261207T031504Z/source-snapshot/wows_autopilot/motion_observer.py'
    if hashlib.sha256(baseline.read_bytes()).hexdigest()!='0d41a9bb324322d906038e746445b731c3afb5643e7115f23e726f45386daae3':
        raise ValueError('archived observer hash mismatch')
    spec=importlib.util.spec_from_file_location('wows_autopilot.wp3_baseline_observer',baseline)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    old=module.MotionObserver(model.parameters,width,height,allow_moving_start=True,dynamics=model)
    motions=[];times=[];controls=[];candidates=[];sequences=[]
    builder=None
    with (folder/'director-frames.jsonl').open(encoding='utf8') as stream:
        for line in stream:
            frame=json.loads(line);stamp=datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
            if builder is None:
                builder=WorldBuilder(map_dimensions=dict(build='13699633',map=arena['mapName'],width_km=width,height_km=height,scenario=component_rows(frame,'battleInfo')[0]['scenario'],source='caller_supplied_arena_dimensions'),static_maps=load_default_static_maps())
            w=builder.build(frame,stamp)
            state,c=old.update(w);candidate,actual_controls=obs.update(w)
            assert c==actual_controls
            times.append(w.game_clock);motions.append(state);controls.append(c);candidates.append(candidate)
            sequences.append(w.sequence)
    groups=defaultdict(list);allrows=[];skips=0
    for i,t in enumerate(times):
        j=bisect.bisect_left(times,t+30,i+1)
        if j==len(times):break
        if any(controls[k]!=controls[i] or times[k]-times[k-1]>1 for k in range(i+1,j+1)):continue
        u=(t+30-times[j-1])/(times[j]-times[j-1])
        end=np.array([getattr(motions[j-1],s)+(getattr(motions[j],s)-getattr(motions[j-1],s))*u for s in ('x','north')])
        errs=[]
        for initial,dynamics in ((motions[i],model),(candidates[i],evaluated)):
            final=rollout(initial,[(controls[i],30.)],dynamics.parameters,dt=.5,initial_controls=controls[i],step_function=dynamics.advance)[-1][1]
            errs.append(1000*math.hypot(final.x-end[0],final.north-end[1]))
        prior=bisect.bisect_left(times,t-2);v=abs(motions[i].speed_knots)
        acc=(v-abs(motions[prior].speed_knots))/(t-times[prior]) if prior<i else 0
        tag=('under10' if v<10 else '10to20' if v<=20 else 'over20',str(abs(controls[i].rudder)),
             'accelerating' if acc>.1 else 'decelerating' if acc<-.1 else 'steady')
        if turn_windows is not None and (tag==('under10','2','steady') or tag[:2]==('over20','2')):
            heading_delta=lambda a,b:(b-a+180)%360-180
            start=candidates[i]
            heading=motions[j-1].heading_deg+u*heading_delta(motions[j-1].heading_deg,motions[j].heading_deg)
            turn_windows.append(dict(capture=capture,sequence=sequences[i],clock=t,
                gear=controls[i].telegraph,rudder=controls[i].rudder,tag='/'.join(tag),
                initial_speed_kn=start.speed_knots,end_estimate_kn=candidates[j-1].speed_knots+
                    u*(candidates[j].speed_knots-candidates[j-1].speed_knots),
                forecast_speed_kn=final.speed_knots,position_error_m=errs[-1],
                observed_chord_m=1000*math.hypot(end[0]-start.x,end[1]-start.north),
                forecast_chord_m=1000*math.hypot(final.x-start.x,final.north-start.north),
                observed_turn_deg=heading_delta(start.heading_deg,heading),
                forecast_turn_deg=heading_delta(start.heading_deg,final.heading_deg)))
            if tag[0]=='over20':
                # Diagnostic oracle: substitute recorded speed at each slice.
                # Heading, slip, rudder, engine state and position still propagate.
                oracle=start
                for k in range(i,j):
                    duration=min(times[k+1],t+30)-times[k]
                    oracle=evaluated.advance(replace(oracle,speed_knots=candidates[k].speed_knots),
                                         controls[i],duration)
                turn_windows[-1].update(oracle_position_error_m=1000*math.hypot(oracle.x-end[0],oracle.north-end[1]),
                                        oracle_turn_deg=heading_delta(start.heading_deg,oracle.heading_deg))
        groups['/'.join(tag)].append(errs);pooled['/'.join(tag)].append(errs);allrows.append(errs)
    def stats(vals):
        a,b=zip(*vals);return dict(n=len(a),old_median_m=median(a),endpoint_median_m=median(b),old_rmse_m=math.sqrt(np.mean(np.square(a))),endpoint_rmse_m=math.sqrt(np.mean(np.square(b))))
    return dict(capture=capture,all=stats(allrows),unpaired_insufficient_history=skips,by_speed_rudder_accel={k:stats(v) for k,v in sorted(groups.items())})

if __name__=='__main__':
    pooled=defaultdict(list)
    out=[comparison(n,pooled) for n in json.loads((ROOT/'output/wp-plans/WP2/plan.json').read_bytes())['replay_captures']]
    (ROOT/'output/wp-reports/WP3-integrated-battle-groups.json').write_text(json.dumps(out,indent=2))
    pooled_report={}
    for key,pairs in pooled.items():
        before,after = map(median,zip(*pairs))
        pooled_report[key]=dict(n=len(pairs),old_median_m=before,new_median_m=after,
                                passes=after<=1.05*before if len(pairs)>=30 else None)
    (ROOT/'output/wp-reports/WP3-pooled-strata.json').write_text(json.dumps(pooled_report,indent=2))
    print([(r['capture'],r['all']) for r in out])
