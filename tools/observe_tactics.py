"""Read-only live tactical evaluation. No input backend is imported."""
import json
import sys
import time
from pathlib import Path
from dataclasses import asdict
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.tactics import TacticalEvaluator
source=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe/snapshot.json')
builder=WorldBuilder();evaluator=TacticalEvaluator(ROOT/'assets/parameters/13699633')
rows=[];last=-1
for _ in range(12):
    try: frame=json.loads(source.read_text(encoding='utf-8'))
    except json.JSONDecodeError:
        time.sleep(.1);continue
    if frame['sequence']==last:
        time.sleep(.2);continue
    last=frame['sequence']
    world=builder.build(frame)
    rows.append({'world':asdict(world),'assessment':evaluator.assess(world,frame)})
    if len(rows)>=3:break
    time.sleep(.6)
if len(rows)<3:raise RuntimeError('insufficient fresh observations')
report={'source':'live structured telemetry plus local GameParams','samples':rows,
        'game_inputs_sent':0,'tactical_execution_verified':False}
(ROOT/'output/live-tactics.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'sample_count':len(rows),'visible_enemies':len(rows[-1]['assessment']['enemies']),
                  'roster_profiles':[r['static']['parameter_name'] for r in rows[-1]['assessment']['public_roster']
                                     if r['combat_profile'] is not None],
                  'game_inputs_sent':0},ensure_ascii=False,indent=2))
