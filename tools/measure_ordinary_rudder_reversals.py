"""Measure steer-command reversals on ordinary navigation frames from four game archives."""
from collections import Counter
from datetime import datetime,timezone
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.motion_observer import MotionObserver
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.world_state import WorldBuilder,component_rows

def summarize(folder):
    arena=json.loads((folder/'director-public-map.json').read_bytes())
    controls={}
    for r in map(json.loads,(folder/'director-training.jsonl').open(encoding='utf8')):
        nav=r.get('navigation') or {}
        if r.get('kind')=='tactical_decision' and nav.get('control'):
            controls[r['source_frame']]=nav['control']['rudder']
    model,_=load_shared_motion(ROOT)
    w,h=arena['widthKm'],arena['heightKm'];observer=MotionObserver(model.parameters,w,h,allow_moving_start=True,dynamics=model)
    builder=None;previous=None;elapsed=0;free=0;changes=[];last_direction=None;reversals=[];groups=[]
    for f in map(json.loads,(folder/'director-frames.jsonl').open(encoding='utf8')):
        if builder is None:
            builder=WorldBuilder(map_dimensions=dict(build='13699633',map=arena['mapName'],width_km=w,height_km=h,scenario=component_rows(f,'battleInfo')[0]['scenario'],source='caller_supplied_arena_dimensions'),static_maps=load_default_static_maps())
        world=builder.build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc))
        motion,_=observer.update(world);seq=f['sequence'];t=world.game_clock
        if motion.obstructed or seq not in controls:
            previous=None;last_direction=None;reversals=[];continue
        v=controls[seq];free+=1
        if previous and 0<t-previous[0]<=1.5:
            elapsed+=t-previous[0]
            if v!=previous[1]:
                direction=1 if v>previous[1] else -1
                changes.append(seq)
                if last_direction is not None and direction!=last_direction:
                    reversals=[p for p in reversals if t-p[0]<=10]+[(t,seq)]
                    if len(reversals)>=2:
                        if groups and groups[-1]['end']>=reversals[0][0]:
                            groups[-1].update(end=t,last_frame=seq)
                        else:groups.append(dict(start=reversals[0][0],first_frame=reversals[0][1],end=t,last_frame=seq))
                last_direction=direction
        else:last_direction=None;reversals=[]
        previous=(t,v)
    return dict(capture=folder.name,free_frames=free,continuous_free_seconds=elapsed,desired_rudder_changes=len(changes),
                episodes=len(groups),episodes_per_minute=60*len(groups)/elapsed if elapsed else None,windows=groups)

if __name__=='__main__':
    dirs=ROOT/'evidence/telemetry/trials'
    sources=json.loads((ROOT/'output/wp-plans/WP2/plan.json').read_bytes())['replay_captures']+[next(dirs.glob('asymmetric*105101*')).name]
    rows=[summarize(dirs/s) for s in sources]
    (ROOT/'output/wp-reports/WP6-ordinary-rudder-rate.json').write_text(json.dumps(rows,indent=2))
    for r in rows:print(r['capture'],r['free_frames'],r['episodes'],r['episodes_per_minute'])

