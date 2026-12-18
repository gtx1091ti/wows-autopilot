"""Causal start state plus recorded helm interventions; no future pose feedback.

The observed target clock may follow the requested horizon by up to one full
sample. Simulate to that exact time. An input is effective after a common
0.15s command delay, never before its recorded key. Same schedule for all models.
"""
from pathlib import Path
import json,sys,math,argparse
from types import SimpleNamespace as NS
from dataclasses import replace
from bisect import bisect_left
import numpy as np

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import Controls,MotionState
from wows_autopilot.motion_observer import MotionObserver
from wows_autopilot.sampled_speed import trace_rows
from wows_autopilot.fleet_motion import prior,from_frame


def read_trial(folder):
    rows=[json.loads(v) for v in (folder/'samples.jsonl').read_bytes().splitlines() if v]
    frame=json.loads((folder/'initial.json').read_bytes())
    cfg=from_frame(frame,active_boost=False)
    if (folder/'mobility.json').is_file():
        timeline=json.loads((folder/'mobility.json').read_bytes())
        for row in rows:
            row['mobility']=tuple(next(m for s,m in reversed(timeline) if s<=row['seq']))
    if len(rows)<12 or any(s['t']<=p['t'] for p,s in zip(rows,rows[1:])):
        raise ValueError('incomplete or nonmonotonic trial')
    return cfg,frame,rows


def observe(rows,model):
    family=model if hasattr(model,'for_world') else None
    if family:model=family.for_world(None)[0]
    observer=MotionObserver(model.parameters,36.,36.,dynamics=model)
    observer.fleet_models=family
    states=[]
    for s in rows:
        own=NS(own=True,entity_id=1,metric_xz_km=(s['x'],s['north']),native_xz=(s['x']/.03,s['north']/.03),
               map_xy=s['map'],heading_degrees=s['heading'])
        world=NS(ships=[own],map_name='ocean',source_session='isolated',battle_serial=1,
                 game_clock=s['clock'],speed_knots=s['speed'],telegraph=s['gear'],rudder_command=s['rudder_command'],
                 rudder_radians=s['rudder'],sequence=s['seq'],native_unit_km=.03,native_position_samples=trace_rows(s['trace']),mobility=tuple(s.get('mobility') or ()))
        sample=observer.sample(world)
        # Native position at the anchor is measured, not a fitted map origin.
        states.append(replace(sample.state,x=s['x'],north=s['north']))
    return states


def intervals(rows,i,end,latency=.15):
    # Use the recorded actions, not future HUD detents. A later failed
    # intervention must remain visible in the score.
    g,r=rows[i]['gear'],rows[i]['rudder_command']
    time=rows[i]['t']
    for j in range(i,end):
        t=rows[j]['t']+latency
        if t>=rows[end]['t']:break
        if not rows[j]['keys']:continue
        yield time,t,Controls(g,r)
        time=t
        for k in rows[j]['keys']:
            g=max(-1,min(4,g+(k=='w')-(k=='s')))
            r=max(-2,min(2,r+(k=='e')-(k=='q')))
    yield time,rows[end]['t'],Controls(g,r)


def run(model,state,program,dt=.25):
    for t0,t1,control in program:
        while t1-t0>1e-8:
            step=min(dt,t1-t0)
            state=model.advance(state,control,step)
            t0+=step
    return state


def speed_truth(rows):
    # Displacement around the scoring instant supplies independent speed truth.
    # It is never exposed to the predictor or to observer initialization.
    y=np.array([v for r in rows for v in (r.get('trace') or {}).get('rows',[])])
    if len(y)<20:raise ValueError('missing own position channel')
    t=np.array([s['clock'] for s in rows])
    a=np.maximum(t-.55,y[0,0]);b=np.minimum(t+.55,y[-1,0])
    dx,dn=[(np.interp(b,y[:,0],v)-np.interp(a,y[:,0],v))*.03/(b-a) for v in y.T[1:]]
    return np.hypot(dx,dn)/.0026854


def score(rows,model,horizons=(5,15,30),stride=4,latency=.15):
    times=[s['t'] for s in rows];states=observe(rows,model);speeds=speed_truth(rows)
    output=[]
    for h in horizons:
        for i in range(0,len(rows),stride):
            end=bisect_left(times,times[i]+h)
            if end>=len(rows) or any(times[j]-times[j-1]>.8 for j in range(i+1,end+1)):continue
            program=list(intervals(rows,i,end,latency))
            # A model at the launch instant may use the currently observed
            # skill state. Never use future mobility values inside this window.
            active=model.for_world(NS(mobility=tuple(rows[i].get('mobility') or ())))[0] if hasattr(model,'for_world') else model
            prediction=run(active,states[i],program)
            actual=rows[end]
            output.append(dict(h=h,start=times[i],elapsed=times[end]-times[i],changes=len(program)-1,
                  yaw=(prediction.heading_deg-actual['heading']+180)%360-180,
                  distance=1000*math.hypot(prediction.x-actual['x'],prediction.north-actual['north']),
                  speed=prediction.speed_knots-float(speeds[end]),
                  rudder=prediction.rudder_fraction-actual['rudder']/math.radians(active.parameters.max_rudder_angle_deg)))
    return output


def summarize(values):
    return {str(h):dict(n=len(part),**{k:[round(float(v),4)for v in
                    np.percentile(np.abs([p[k]for p in part]),[50,90,99])] for k in ('speed','yaw','distance','rudder')})
            for h in sorted({p['h']for p in values}) if (part:=[p for p in values if p['h']==h])}


def main(folder,out):
    from wows_autopilot import fleet_motion
    summary={}
    for trial in sorted(folder.glob('fleet-*')):
        if not (trial/'initial.json').exists():continue
        cfg,f,rows=read_trial(trial)
        cases={'resource':prior(cfg)[0]}
        cases['fleet_static']=fleet_motion.fleet_model(cfg)[0]
        cases['fleet']=fleet_motion.FleetModels(fleet_motion.bind_motion_profile(f))
        table={}
        for label,model in cases.items():
            result=score(rows,model)
            table[label]={'all':summarize(result),'interventions':summarize([r for r in result if r['changes']])}
            print(cfg.name,label,'30s',table[label]['all'].get('30'))
        summary[trial.name]=dict(ship=cfg.name,build=cfg.identity()['build'],n=len(rows),equipment=list(cfg.equipment),cases=table)
    out.write_text(json.dumps(summary,indent=2),encoding='utf8')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('input',type=Path);p.add_argument('out',type=Path)
    args=p.parse_args();main(args.input,args.out)
