"""Verify JS terminal prediction against the existing Python neutral braking program."""
import json
import math
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.braking import braking_trajectory
from wows_autopilot.control_rollout import MotionState,Controls
from wows_autopilot.motion_runtime import load_shared_motion

def main():
    model,bundle=load_shared_motion(ROOT)
    rows=json.loads((ROOT/'output/wp-reports/WP3-Shards-dynamic-screen.json').read_bytes())['rows']
    cases=[]
    for row in rows[::10]:
        for rudder,hold in ((0,0),(-2,4),(1,12),(2,18)):
            cases.append(dict(t=row['now'],start=row['motion'],current=dict(telegraph=row['applied']['gear'],
                              rudder=row['applied']['rudder']),program=dict(rudder=rudder,hold=hold)))
    code="""
    const {createDynamics}=require('./wows_autopilot/shared_motion.js');
    const {projectNeutralStop}=require('./wows_autopilot/terminal_braking.js');
    const {bundle,cases}=JSON.parse(require('fs').readFileSync(0,'utf8'));
    const model=createDynamics(bundle);
    console.log(JSON.stringify(cases.map(c=>projectNeutralStop(model,c.start,c.current,c.program))));
    """
    proc=subprocess.run(['node','-e',code],cwd=ROOT,input=json.dumps(dict(bundle=bundle,cases=cases)),
                        check=True,capture_output=True,text=True)
    differences=[];changed=0;max_time=0
    for c,js in zip(cases,json.loads(proc.stdout),strict=True):
        py=braking_trajectory(model,MotionState(**c['start']),Controls(**c['current']),
                              rudder=c['program']['rudder'],rudder_hold_s=c['program']['hold'])
        elapsed,s=py['trace'][-1]
        changed+=int(js['stopped']!=py['stopped'])
        max_time=max(max_time,abs(js['elapsed']-elapsed))
        differences.append(math.hypot(s.x-js['state']['x'],s.north-js['state']['north']))
    report=dict(cases=len(cases),max_position_error_m=max(differences)*1000,max_time_error_s=max_time,
                changed_stop_flags=changed,scope='nominal timing only')
    (ROOT/'output/wp-reports/WP3-neutral-brake-parity.json').write_text(json.dumps(report,indent=2))
    print(report)
    if changed or max_time>1e-8 or max(differences)>1e-8:raise SystemExit(1)

if __name__=='__main__':main()
