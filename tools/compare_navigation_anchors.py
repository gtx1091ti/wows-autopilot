"""Paired retrospective test of observed map marker vs verified native position.

Both forecasts use the same causal initial motion estimate and the same replayed
control changes. Future poses never refresh the prediction. Controls enter on
the first sample which observes them; this is not a measurement of input delay.
"""
from collections import defaultdict
from dataclasses import replace
from datetime import datetime,timezone
import argparse,json,math,sys
from pathlib import Path
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.motion_observer import MotionObserver
from wows_autopilot.world_state import WorldBuilder,component_rows,own_navigation_position


def load(folder,model,*,motion_samples=None,displacement_only=False):
    with (folder/'director-training.jsonl').open('rb') as lines:
        proof=next((json.loads(line)['calibration'] for line in lines
                    if b'"map_projection_calibration_verified"' in line),None)
    if not proof or proof['capture_id']!=folder.name:raise ValueError('missing capture-specific projection')
    if proof['own_parameter_id']!=model.identity['ship_parameter_id'] or proof['build']!=model.identity['build']:
        raise ValueError('motion inputs do not match the observed ship and build')
    w,h=proof['width_km'],proof['height_km']
    builder=WorldBuilder(map_dimensions=dict(build=proof['build'],map=proof['map_name'],scenario=proof['scenario'],
        width_km=w,height_km=h,source='verified map for replay'))
    observer=MotionObserver(model.parameters,w,h,allow_moving_start=True,dynamics=model)
    records=[];accepted=False
    with (folder/'director-frames.jsonl').open('rb') as lines:
        for line in lines:
            f=json.loads(line)
            if not accepted and builder.context and f['sequence']>proof['world_source_frame']:
                builder.accept_map_projection_calibration(proof)
                accepted=True
            world=builder.build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc))
            own=next((s for s in world.ships if s.own),None)
            if not own or not own.alive or own.map_xy is None or own.metric_xz_km is None:continue
            if motion_samples is None:
                state,c=observer.update(world)
            else:
                sample=observer.sample(world)
                motion_samples[world.sequence]=sample
                state,c=sample.for_world(world)
            # Early samples have no bound origin. They can only be used for
            # relative displacement from native coordinates, not absolute error.
            bound=own_navigation_position(world,own,w,h)[2]=='native_affine'
            if not bound and not (displacement_only and own.native_xz is not None):continue
            # Reference is evaluated directly from the raw ship pose and proof, independent of the observer.
            position=f['own_ship']['position']
            native=((position['x']-proof['origin_native']['x'])*proof['native_unit_km']+w/2,
                    (position['z']-proof['origin_native']['z'])*proof['native_unit_km']+h/2)
            if bound and math.dist(native,(state.x,state.north))>.001:raise ValueError('origin differs from raw native position')
            marker=(own.map_xy[0]*w,(1-own.map_xy[1])*h)
            records.append((world.game_clock,world.sequence,state,c,native,marker))
    return records


def paired(records,model,*,initial_adjustment=None):
    for i in range(0,len(records),3):
        t,seq,initial,controls,origin,marker=records[i]
        if initial.obstructed or initial.n_points<5:continue
        east=marker[0]-initial.x
        north=marker[1]-initial.north
        state=initial if initial_adjustment is None else initial_adjustment(i,initial)
        now=t;changes=0
        horizons=[1,3,5,15]
        for j in range(i+1,len(records)):
            end,next_seq,actual,observed,point,_=records[j]
            if end-now>1 or end<=now or actual.obstructed or next_seq!=records[j-1][1]+1:break
            while end-now>1e-9:
                dt=min(.25,end-now)
                state=model.advance(state,controls,dt)
                now+=dt
            now=end
            if end-t>=horizons[0]-.25:
                h=horizons.pop(0)
                if abs(end-t-h)<=.26:
                    # The free-motion equations are translation invariant.
                    before=math.dist((state.x+east,state.north+north),point)*1000
                    after=math.dist((state.x,state.north),point)*1000
                    yield dict(seq=seq,h=h,changes=changes,marker_m=before,native_m=after,
                        speed=initial.speed_knots,heading_error=abs((state.heading_deg-actual.heading_deg+180)%360-180))
                if not horizons:break
            if controls!=observed:changes+=1
            controls=observed


def stats(rows):
    def summary(key):
        values=np.array([r[key] for r in rows])
        return dict(median=round(float(np.median(values)),3),p95=round(float(np.percentile(values,95)),3))
    return dict(n=len(rows),marker_m=summary('marker_m'),native_m=summary('native_m'),
                heading_deg=summary('heading_error'),improved=int(sum(r['native_m']<r['marker_m'] for r in rows)))


def summarize(rows):
    groups=defaultdict(list)
    for r in rows:
        groups[str(r['h'])].append(r)
        if r['changes']:groups[str(r['h'])+'_changed'].append(r)
    return {key:stats(v) for key,v in groups.items()}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('folders',type=Path,nargs='+')
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    model,_=load_shared_motion(ROOT,candidate_path='output/controlled-motion-candidate-v9.json')
    totals=[];cases={}
    for folder in args.folders:
        records=load(folder,model)
        rows=list(paired(records,model))
        if not rows:raise ValueError('no verified windows: '+str(folder))
        cases[folder.name]=summarize(rows)
        totals.extend(rows)
    result=dict(model=model.identity,scope='Paired replay with observed commands, post-calibration only. Overlapping windows.',
                captures=cases,overall=summarize(totals))
    args.output.write_text(json.dumps(result,indent=2),encoding='utf8')
    for name,values in result['overall'].items():print(name,values)

