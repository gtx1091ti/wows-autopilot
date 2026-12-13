"""Counterfactual neutral/reverse stops on the unaltered Shards approach."""
import json
import math
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.braking import braking_trajectory
from wows_autopilot.control_rollout import MotionState, Controls
from wows_autopilot.motion_runtime import load_shared_motion


def evaluate():
    reports=ROOT/'output/wp-reports'
    rows=json.loads((reports/'WP3-Shards-dynamic-screen.json').read_bytes())['rows']
    model,_=load_shared_motion(ROOT)
    candidates=[]
    for row in rows:
        if row['distance']>2 or row['speed']<1 or row['now']>416:
            continue
        state=MotionState(**row['motion'])
        current=Controls(row['applied']['gear'],row['applied']['rudder'])
        goal=row['destination']['destination']
        for gear in (0,-1):
            result=braking_trajectory(model,state,current,brake_gear=gear)
            elapsed,end=result['trace'][-1]
            candidates.append(dict(t=row['now'],speed=row['speed'],distance=row['distance'],gear=gear,
                                   stopped=result['stopped'],elapsed=elapsed,
                                   error=math.hypot(end.x-goal['x'],end.north-goal['n'])))
    (reports/'WP3-Shards-stop-counterfactual.json').write_text(json.dumps(candidates,indent=2))
    for gear in (0,-1):
        options=[r for r in candidates if r['gear']==gear and r['stopped']]
        print(gear,min(options,key=lambda r:r['error']),[r['t'] for r in options if r['error']<=.075])
if __name__=='__main__':evaluate()
