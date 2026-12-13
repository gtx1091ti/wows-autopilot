"""Compare the timing of observed control steps against measured paths (retroactive, not a live forecast)."""
from bisect import bisect_left
from collections import defaultdict
from datetime import datetime,timezone
from pathlib import Path
import argparse,json,math,sys
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder,component_rows
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.motion_observer import MotionObserver
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.control_rollout import Controls

def audit(folder,model,horizon,receipt_delays=None):
    arena=json.loads((folder/'director-public-map.json').read_bytes())
    width,height=arena['widthKm'],arena['heightKm']
    observer=MotionObserver(model.parameters,width,height,allow_moving_start=True,dynamics=model)
    raw=[];sample_index={}
    builder=None
    with (folder/'director-frames.jsonl').open(encoding='utf8') as fp:
        for line in fp:
            if not line.endswith('\n'):continue
            f=json.loads(line)
            if builder is None:
                builder=WorldBuilder(map_dimensions=dict(build='13699633',map=arena['mapName'],width_km=width,height_km=height,
                    scenario=component_rows(f,'battleInfo')[0]['scenario'],source='caller_supplied_arena_dimensions'),
                    static_maps=load_default_static_maps())
            world=builder.build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc))
            own=next((s for s in world.ships if s.own),None)
            if not own or not own.alive or not own.map_xy:continue
            state,ctrl=observer.update(world)
            sample_index[world.sequence]=len(raw);raw.append((world.game_clock,state,ctrl))
    if not raw:return dict(capture=folder.name,windows=0)
    times=[r[0] for r in raw];insertions=defaultdict(list);key_axis={'w':('telegraph',1),'s':('telegraph',-1),'e':('rudder',1),'q':('rudder',-1)}
    with (folder/'director-training.jsonl').open(encoding='utf8') as fp:
        for line in fp:
            if not line.endswith('\n') or '"scoped_input"' not in line:continue
            r=json.loads(line).get('receipt') or {}
            if r.get('kind')!='navigation_key' or r.get('input_inserted') is not True or r.get('key') not in key_axis:continue
            j=sample_index.get(r.get('observed_sequence'))
            if j is None:continue
            axis,delta=key_axis[r['key']];insertions[(axis,getattr(raw[j][2],axis)+delta)].append(r['now_game'])
    events=[]
    for i in range(1,len(raw)):
        for axis in ('telegraph','rudder'):
            value=getattr(raw[i][2],axis)
            if getattr(raw[i-1][2],axis)!=value:
                matches=[s for s in insertions[axis,value] if times[i]-3<=s<=times[i]]
                earliest=max(times[i-1],max(matches)) if matches else times[i]
                events.append((i,axis,value,earliest,max(matches) if matches else times[i]))
    groups=defaultdict(list)
    for start in range(0,len(raw),4):
        end=bisect_left(times,times[start]+horizon-.25)
        if end>=len(raw) or abs(times[end]-times[start]-horizon)>.26:continue
        if any(times[j+1]-times[j]>1.2 or raw[j][1].obstructed or raw[j+1][1].obstructed or
               abs(raw[j+1][1].speed_knots-raw[j][1].speed_knots)>3.5*(times[j+1]-times[j]) for j in range(start,end)):continue
        changes=[e for e in events if start<e[0]<=end]
        if not any(times[idx]-earliest>.01 for idx,_,_,earliest,_ in changes):continue
        methods=[(1.,'at_observation'),(.5,'midpoint'),(0.,'earliest_possible')]
        if receipt_delays:methods.append((None,'prior_interval_estimate'))
        for fraction,tag in methods:
            s=raw[start][1];c=raw[start][2];now=times[start]
            steps=sorted((max(earliest,min(times[idx],sent+receipt_delays[axis])) if fraction is None else
                          earliest+fraction*(times[idx]-earliest),axis,value) for idx,axis,value,earliest,sent in changes)
            for deadline,axis,value in steps+[(times[end],None,None)]:
                while deadline-now>1e-8:
                    dt=min(.25,deadline-now);s=model.advance(s,c,dt);now+=dt
                if axis:c=Controls(value,c.rudder) if axis=='telegraph' else Controls(c.telegraph,value)
            actual=raw[end][1]
            groups[tag].append((1000*math.hypot(s.x-actual.x,s.north-actual.north),
                                abs((s.heading_deg-actual.heading_deg+180)%360-180),abs(s.speed_knots-actual.speed_knots)))
    return dict(capture=folder.name,windows=len(groups['at_observation']),transitions=len(events),
                groups={k:{field:dict(p50=float(np.percentile(data,50)),p95=float(np.percentile(data,95)))
                        for field,data in zip(('position_m','heading_deg','speed_kn'),zip(*arr))} for k,arr in groups.items()})

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('captures',nargs='+');parser.add_argument('--output',type=Path,required=True);parser.add_argument('--horizon',type=float,default=15.)
    parser.add_argument('--prior-ack-report',type=Path,help='Separate earlier capture used to estimate per-axis latency as half the median observed acknowledgement interval')
    args=parser.parse_args();delays=None;prior=None;results=[]
    if args.prior_ack_report:
        prior=json.loads(args.prior_ack_report.read_bytes())
        if prior['capture']>=min(args.captures):raise ValueError('calibration capture must precede all tested captures')
        delays={axis:prior['ack_s_by_axis'][key]['p50']/2 for axis,key in [('telegraph','gear'),('rudder','rudder')]}
    for c in args.captures:
        folder=ROOT/'evidence/telemetry/trials'/c
        identity=json.loads((folder/'director-training-summary.json').read_bytes())['motion_model_identity']
        m,bundle=load_shared_motion(folder/'source-snapshot',candidate_path=identity['candidate_path'])
        if bundle['identity']!=identity:raise ValueError('archive model mismatch')
        results.append(dict(audit(folder,m,args.horizon,delays),model=identity))
    args.output.write_text(json.dumps(dict(prior_capture=prior['capture'] if prior else None,estimated_delay_s=delays,horizon=args.horizon,results=results,
        scope='Retrospective sensitivity on matched control changes only; no unknown step is moved earlier. Overlapping windows are not independent.'),indent=2),encoding='utf8')
    print([(r['capture'],r['windows']) for r in results])
