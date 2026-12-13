"""Replay the terminal leg with the production per-axis ACK arbiter; no game I/O."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import itertools
import json
import math
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.control_feedback import ControlFeedback,navigation_interval
from wows_autopilot.control_rollout import Controls,MotionState
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.navigation_receipts import after_key


def terminal(model,plan,ack_delay,stretch):
    feedback=ControlFeedback(replan_missed_input=True)
    s=MotionState(**plan['motion']);current=Controls(**plan['current']);pending=None;last=-10
    keys=[]
    for tick in range(321):
        t=tick*.25
        if pending and t>=pending[0]:
            current=after_key(current,pending[1]);pending=None
        if tick%2==0:
            feedback.acknowledge(current,tick,t)
            target=Controls(0,plan['rudder'] if t<plan['hold'] and abs(s.speed_knots)>=1 else 0)
            key=feedback.preview_key(current,target,tick,t)
            if key and t-last>=navigation_interval(key):
                feedback.submitted(key,current,target,tick,t)
                pending=t+ack_delay,key
                keys.append((t,key));last=t
            if not pending and current==Controls(0,0) and abs(s.speed_knots)<.05 and abs(s.rudder_fraction)<.025 and abs(s.yaw_rate_deg_s)<.12:
                goal=plan['goal'];start=plan['approachFrom']
                dx,dn=goal['x']-start['x'],goal['n']-start['n']
                along=((s.x-goal['x'])*dx+(s.north-goal['n'])*dn)/math.hypot(dx,dn)
                return dict(error_m=1000*math.hypot(s.x-goal['x'],s.north-goal['n']),along_m=1000*along,
                            overshot=along>0,time=t,keys=keys)
        new=model.advance(s,current,.25/stretch)
        s=replace(new,x=s.x+(new.x-s.x)*stretch,north=s.north+(new.north-s.north)*stretch)
    return dict(error_m=None,time=t,keys=keys)


def main():
    model,bundle=load_shared_motion(ROOT)
    def run(origin):
        process=subprocess.run(['node','tools/rehearse_shards_destination.cjs','--timing-grid',json.dumps(origin)],
            cwd=ROOT,input=json.dumps(bundle),capture_output=True,text=True,check=True,timeout=180)
        row=json.loads(process.stdout)
        if row['program']:
            row['executions']={f'{delay}/{stretch}':terminal(model,row['program'],delay,stretch)
                               for delay,stretch in itertools.product((.5,2.),(1.,1.04))}
        return dict(origin=origin,**row)
    with ThreadPoolExecutor(max_workers=3) as pool:
        rows=list(pool.map(run,itertools.product((-.05,0,.05),(-.05,0,.05),(-1,0,1))))
    (ROOT/'output/wp-reports/WP3-Shards-axis-ack-grid.json').write_text(json.dumps(rows,indent=2))
    print('triggered',sum(bool(r['program']) for r in rows),'of',len(rows))
    from statistics import median
    for key in ('0.5/1.0','0.5/1.04','2.0/1.0','2.0/1.04'):
        errors=[r['executions'][key]['error_m'] for r in rows if r.get('executions')]
        if errors:print(key,median(errors),max(errors))

if __name__=='__main__':main()
