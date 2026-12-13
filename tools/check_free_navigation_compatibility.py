"""Replay unchanged free-motion guards with the actual requested controls."""
import json
from collections import Counter

from audit_wp3_battle_speed import ROOT, MotionObserver, WorldBuilder, component_rows, load_default_static_maps, load_shared_motion, datetime, timezone
from shore_guard_versions import baseline as validate_navigation
from wows_autopilot.navigation_validation import validate_navigation as evaluate
from wows_autopilot.control_rollout import Controls
from wows_autopilot.torpedo_tracking import TorpedoTracker


def check(capture):
    folder=ROOT/'evidence/telemetry/trials'/capture
    arena=json.loads((folder/'director-public-map.json').read_bytes())
    commands={}
    for line in (folder/'director-training.jsonl').open(encoding='utf8'):
        r=json.loads(line)
        if r.get('kind')=='tactical_decision' and (r.get('navigation') or {}).get('control'):
            commands[r['source_frame']]=Controls(**r['navigation']['control'])
    width,height=arena['widthKm'],arena['heightKm'];model,_=load_shared_motion(ROOT)
    observer=MotionObserver(model.parameters,width,height,allow_moving_start=True,dynamics=model)
    tracker=TorpedoTracker();builder=None;counts=Counter();changed=[]
    for line in (folder/'director-frames.jsonl').open(encoding='utf8'):
        f=json.loads(line);seq=f['sequence']
        if builder is None:
            builder=WorldBuilder(map_dimensions=dict(build='13699633',map=arena['mapName'],width_km=width,
                height_km=height,scenario=component_rows(f,'battleInfo')[0]['scenario'],
                source='caller_supplied_arena_dimensions'),static_maps=load_default_static_maps())
        w=builder.build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc))
        s,_=observer.update(w);tracks=tracker.update(w,f,width,height)
        if s.obstructed or seq not in commands:
            counts['obstructed' if s.obstructed else 'no_recorded_order']+=1
            continue
        args=(w,f,s,commands[seq],model.parameters,arena,tracks,w.game_clock)
        before=validate_navigation(*args,dynamics=model);after=evaluate(*args,dynamics=model)
        counts['unchanged_allowed' if before['allowed'] else 'unchanged_denied']+=int(before==after)
        if before!=after:changed.append(seq)
    return dict(capture=capture,counts=counts,changed=changed)


if __name__=='__main__':
    sources=json.loads((ROOT/'output/wp-plans/WP2/plan.json').read_bytes())['replay_captures']
    result=[check(c) for c in sources]
    (ROOT/'output/wp-reports/WP6-free-guard-compatibility.json').write_text(json.dumps(result,indent=2))
    print(result)
