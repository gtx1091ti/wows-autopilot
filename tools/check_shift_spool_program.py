"""Replay equipment spool during observed 2->3->4 transitions in stationary-start programs."""
import argparse
from dataclasses import replace
import json
import math
from pathlib import Path

import numpy as np
from check_turn_drag_programs import ROOT,load_shared_motion,MotionState,ShipMotionModel,receipt_programs


def compare(path,base,alternative):
    records=list(map(json.loads,path.open(encoding='utf8')))
    samples=[r for r in records if r.get('kind')=='sample']
    first=samples[0]
    if any(first[k] for k in ('speed_knots','telegraph','rudder_command')):raise ValueError('stationary start required')
    programs,_=receipt_programs(records)
    def pos(sample):
        return np.array([sample['native_position']['x'],sample['native_position']['z']])*.03
    a=MotionState(*pos(first),first['heading_degrees'],0.,0.,0.,0.)
    times=np.array([r['game_clock'] for r in samples]);xy=np.array([pos(r) for r in samples])
    headings=np.unwrap(np.radians([r['heading_degrees'] for r in samples]))
    def measured(clock):
        return np.array([np.interp(clock,times,xy[:,axis]) for axis in (0,1)])
    b=a;previous=0;third_since=None;active=False;events=[];errors=[]
    for i,program in enumerate(programs):
        now=samples[i]['game_clock']
        for control,duration in program:
            gear=control.telegraph
            if gear!=previous:
                active=(gear==4 and previous==3 and third_since is not None and now-third_since<=3
                        and b.speed_knots>base.parameters.propulsion.boost_limit_forward and b.engine_power>0
                        and b.engine_power<base.parameters.propulsion.power_forward)
                third_since=now if gear==3 and previous==2 else None
                if active:
                    events.append(dict(start_s=now,active_s=0.,entry_kn=b.speed_knots))
                    anchors=(a,b);origin=measured(now);heading=np.interp(now,times,headings)
                previous=gear
            n=math.ceil(duration/.1)
            for _ in range(n):
                dt=duration/n
                a=base.advance(a,control,dt)
                b=(alternative if active else base).advance(b,control,dt)
                if active:
                    events[-1]['active_s']+=dt
                    observed=measured(now+dt)-origin
                    local=[]
                    for start,end in zip(anchors,(a,b)):
                        turn=heading-math.radians(start.heading_deg)
                        x,north=end.x-start.x,end.north-start.north
                        leg=(x*math.cos(turn)+north*math.sin(turn),north*math.cos(turn)-x*math.sin(turn))
                        local.append(1000*math.dist(leg,observed))
                    events[-1]['endpoint_error_m']=local
                    if b.engine_cruising or b.engine_power>=base.parameters.propulsion.power_forward-1e-9:active=False
                now+=dt
        actual=pos(samples[i+1]);errors.append([1000*math.dist((s.x,s.north),actual) for s in (a,b)])
    return dict(source=str(path.relative_to(ROOT)),events=events,
                rms_m=np.sqrt(np.mean(np.square(errors),axis=0)).tolist(),
                p95_m=np.percentile(errors,95,axis=0).tolist())


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('programs',nargs='+',type=Path);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    base,bundle=load_shared_motion(ROOT,candidate_path='output/controlled-motion-candidate-v9.json')
    equipment=json.loads((ROOT/'output/live-motion-profile.json').read_bytes())['parameters']['propulsion']['spool_forward']
    alternate=ShipMotionModel(replace(base.parameters,propulsion=replace(base.parameters.propulsion,spool_forward=equipment)),base.kinematics)
    runs=[compare(p.resolve(),base,alternate) for p in args.programs]
    args.output.write_text(json.dumps(dict(model=bundle['identity'],equipment_spool_s=equipment,
        columns=['baseline','shift_triggered'],programs=runs),indent=2),encoding='utf8')
    for r in runs:print(Path(r['source']).name,len(r['events']),[round(x,2) for x in r['rms_m']])
