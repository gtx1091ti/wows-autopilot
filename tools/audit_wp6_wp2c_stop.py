"""WP6 evidence from the bounded WP2c stopping run, without future pose corrections."""
import json, math, sys
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.motion_observer import MotionObserver
from wows_autopilot.control_rollout import Controls
from wows_autopilot.world_state import WorldBuilder,component_rows
from wows_autopilot.static_map_dimensions import load_default_static_maps

def main(gear_cap=False):
    f=ROOT/'evidence/telemetry/trials/director-training-20261206T235456Z'
    r=json.loads((f/'director-training-summary.json').read_bytes())['stop_recovery']
    rows=[json.loads(l) for l in (f/'probe-journal-full.jsonl').open(encoding='utf8')]
    model,_=load_shared_motion(ROOT)
    if gear_cap:
        from wows_autopilot.motion_dynamics import ShipMotionModel
        model=ShipMotionModel(model.parameters,dict(model.kinematics,turn_drag_gear_cap=True))
    observer=MotionObserver(model.parameters,36,36,allow_moving_start=True,dynamics=model)
    builder=WorldBuilder(static_maps=load_default_static_maps())
    start=r['binding']['start_sequence']
    frames={v['sequence']:v for v in rows}
    for v in rows:
        w=builder.build(v,datetime.fromisoformat(v['utc']).replace(tzinfo=timezone.utc))
        s,cmd=observer.update(w)
        if v['sequence']==start:break
    seed=replace(s,speed_knots=w.speed_knots)
    t0=v['game_clock']
    times={a['source_sequence']:a for a in r['ack_events']}
    # Capture monotonic offsets include time since the opening observation was published.
    stamps=[json.loads(line) for line in (f/'director-training.jsonl').open(encoding='utf8')]
    anchor=next(e['receipt'] for e in reversed(stamps) if e.get('receipt',{}).get('kind')=='navigation_key')
    input_clock=lambda a:anchor['now_game']-t0+a['reserved_at_monotonic']-anchor['now_monotonic']
    programs={k:[] for k in ('send','ack')}
    schedule=[]
    for a in r['input_receipts']:
        ack=times[a['source_sequence']]
        applied=ack['actual']
        t=input_clock(a);obs=frames[ack['observed_sequence']]['game_clock']-t0
        schedule.append(dict(sent_after_first_sample_s=t,first_ack_s=obs,gear=applied,ack_frame=ack['observed_sequence']))
        programs['send'].append((t,applied));programs['ack'].append((obs,applied))
    unit=v['world_units']['native_unit_meters']/1000
    pos=lambda f:(f['own_ship']['position']['x']*unit,f['own_ship']['position']['z']*unit)
    observed={};dist=0.;prev=pos(v)
    def check(out,t,speed,dist,**metadata):
        for name,passed in [('below_0.5',abs(speed)<.5),('zero',speed==0)]:
            if passed and name not in out:out[name]=dict(seconds=t,path_km=dist,**metadata)
    for idx in sorted(i for i in frames if i>=start):
        f0=frames[idx];xy=pos(f0);dist+=math.dist(prev,xy);prev=xy
        speed=next(x['value'] for x in component_rows(f0,'cruise') if x['type']==0)
        check(observed,f0['game_clock']-t0,speed,dist,sequence=idx)
    predictions={}
    for k,program in programs.items():
        if min(t for t,_ in program)<0:raise ValueError('invalid program')
        s=seed;t=0.;dist=0.;gear=cmd.telegraph;events=list(program);cross={}
        while t<120 and len(cross)<2:
            if events and events[0][0]<=t+1e-8:_,gear=events.pop(0)
            dt=min(.025,events[0][0]-t if events else .025)
            new=model.advance(s,Controls(gear,cmd.rudder),dt)
            dist+=math.hypot(new.x-s.x,new.north-s.north);s=new;t+=dt
            check(cross,t,s.speed_knots,dist)
        predictions[k]=cross
    dest=ROOT/'output/wp-reports'/('WP6-T-stop-WP2c.json' if gear_cap else 'WP6-stop-WP2c.json')
    dest.write_text(json.dumps(dict(capture=f.name,seed=asdict(seed),clock_basis='elapsed from first recovery observation; send times mapped via last active receipt with both game and monotonic clocks; ACK times are upper bounds',schedule=schedule,observed=observed,predicted=predictions),indent=2))
    print(schedule,observed,predictions)
if __name__=='__main__':main('--gear-cap' in sys.argv[1:])
