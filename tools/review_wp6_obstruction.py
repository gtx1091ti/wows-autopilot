"""Align qualified low-speed runs, original JS proposals and execution vetoes."""
import json
from collections import Counter

from audit_wp3_battle_speed import ROOT,WorldBuilder,component_rows,load_default_static_maps,datetime,timezone,MotionObserver,load_shared_motion


def main():
    folder=ROOT/'evidence/telemetry/trials/asymmetric-battle-20261206T123500505983Z'
    arena=json.loads((folder/'director-public-map.json').read_bytes())
    model,_=load_shared_motion(ROOT)
    obs=MotionObserver(model.parameters,arena['widthKm'],arena['heightKm'],allow_moving_start=True,dynamics=model)
    groups=[];segment=[];builder=None;last=None
    with (folder/'director-frames.jsonl').open(encoding='utf8') as stream:
        for line in stream:
            f=json.loads(line)
            if builder is None:
                builder=WorldBuilder(map_dimensions=dict(build='13699633',map=arena['mapName'],width_km=arena['widthKm'],
                    height_km=arena['heightKm'],scenario=component_rows(f,'battleInfo')[0]['scenario'],
                    source='caller_supplied_arena_dimensions'),static_maps=load_default_static_maps())
            w=builder.build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc));s,c=obs.update(w)
            if segment and (w.game_clock-last>1.5 or not c.telegraph or s.n_points!=5 or abs(s.speed_knots)>=1):
                groups.append(segment);segment=[]
            if c.telegraph and s.n_points==5 and abs(s.speed_knots)<1:
                segment.append((w.sequence,w.game_clock,c.telegraph,c.rudder))
            last=w.game_clock
    groups.append(segment)
    intervals=[]
    for group in groups:
        if not group or group[-1][1]-group[0][1]<3:
            continue
        start=next(i for i,r in enumerate(group) if r[1]-group[0][1]>=3)
        intervals.append(dict(first=group[0][0],confirmed=group[start][0],last=group[-1][0],
            observed_span_s=group[-1][1]-group[0][1],flagged_span_s=group[-1][1]-group[start][1],
            applied=Counter(str(r[2:]) for r in group[start:]),proposals=Counter(),validation=Counter(),hazards=Counter()))
    with (folder/'director-training.jsonl').open(encoding='utf8') as stream:
        for line in stream:
            row=json.loads(line)
            if row.get('kind')!='tactical_decision':
                continue
            for span in intervals:
                if span['confirmed']<=row['source_frame']<=span['last']:
                    nav=row.get('navigation') or {};ctrl=nav.get('control') or {}
                    span['proposals'][str((ctrl.get('telegraph'),ctrl.get('rudder')))]+=1
                    guard=nav.get('latest_execution_validation') or {}
                    span['validation'][str(guard.get('allowed'))]+=1
                    span['hazards'].update(set(h.get('kind') for h in guard.get('hazards',[])))
    (ROOT/'output/wp-reports/WP6-obstructed-intervals.json').write_text(json.dumps(intervals,indent=2))
    print(json.dumps(intervals,indent=2))


if __name__=='__main__':
    main()
