"""Decode actual archived main gun state using current-build UI constants."""
import json,sys,hashlib
from pathlib import Path
from collections import Counter
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.weapon_ui import decode_main_ui


def main():
    schema_path=ROOT/'assets/ui/13699633/weapon-ui-schema.json';schema=json.loads(schema_path.read_text())
    source=ROOT/'evidence/telemetry/integrated-combat-frames.jsonl'
    states=Counter();ready=Counter();aimed=Counter();lock=Counter();missing=Counter();transitions=Counter()
    before={};frames=0;decoded=0;examples={}
    for line in source.open(encoding='utf-8'):
        frame=json.loads(line);frames+=1;result=decode_main_ui(frame,schema)
        missing.update(result['missing'])
        if result['state']!='decoded_ui_observation':continue
        decoded+=1;ready[len(result['ready_ui_gun_ids'])]+=1;aimed[len(result['ui_ready_and_aimed_gun_ids'])]+=1
        lock[len(result['main_lock_candidate_ids'])]+=1
        context=result['context'];current={}
        for gun in result['guns']:
            states[str(gun['state_name'])]+=1;key=(context,gun['ui_gun_id']);current[key]=gun['state_name']
            if key in before and before[key]!=gun['state_name']:transitions[str(before[key])+' -> '+str(gun['state_name'])]+=1
        before=current
        signature=str((len(result['ready_ui_gun_ids']),len(result['ui_ready_and_aimed_gun_ids'])))
        if signature not in examples:examples[signature]=result
    report={'build':schema['build'],'schema_sha256':hashlib.sha256(schema_path.read_bytes()).hexdigest(),
            'source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'historical_replay_only':True,
            'frames':frames,'own_ui_bound_frames':decoded,'missing':dict(missing),
            'gun_state_observations':dict(states),'ready_gun_count_frames':dict(ready),'ready_and_aimed_count_frames':dict(aimed),
            'main_lock_candidate_count_frames':dict(lock),'state_transitions':dict(transitions),'examples':list(examples.values()),
            'main_lock_live_verified':False,'main_shot_detection_live_verified':False,'weapon_release_authorized':False,
            'game_inputs_sent':0}
    (ROOT/'output/weapon-ui-replay.json').write_text(json.dumps(report,indent=2))
    print(json.dumps({k:v for k,v in report.items() if k!='examples'},indent=2))


if __name__=='__main__':main()
