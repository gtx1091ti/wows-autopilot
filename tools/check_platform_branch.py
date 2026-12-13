"""Numerical check of the offline alternative curve; no director or game input."""
from dataclasses import asdict
import importlib.util
import itertools
import json
import math
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionState,Controls
from wows_autopilot.motion_runtime import load_shared_motion

DRAFT=ROOT/'output/wp-plans/WP6-platform-offline'
spec=importlib.util.spec_from_file_location('wows_autopilot.platform_motion_candidate',DRAFT/'motion_dynamics.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)


def alternate(controls,nominal_endpoint_kn):
    if abs(controls.rudder)!=2:return None
    if controls.telegraph==2:return (2,15.75,1.00)
    if controls.telegraph!=3:return None
    # Select once for the simulated branch, using only a nominal prediction.
    return max(((3,21.30,.945),(3,25.77,.968)),key=lambda p:abs(p[1]-nominal_endpoint_kn))


def run():
    nominal,bundle=load_shared_motion(ROOT)
    model=module.ShipMotionModel(nominal.parameters,dict(nominal.kinematics))
    cases=[];expected=[];nominal_differences=[]
    for gear,rudder,initial_speed in itertools.product((-1,0,1,2,3,4),(-2,0,2),(0.,17.,25.77,34.)):
        ctrl=Controls(gear,rudder)
        src=MotionState(0.,0.,20.,initial_speed,0.,0.,0.,3)
        dt=.25;steps=64;base=src
        for _ in range(steps):base=nominal.advance(base,ctrl,dt)
        platform=alternate(ctrl,base.speed_knots);state=src;points=[]
        for _ in range(steps):
            state=model.advance(state,ctrl,dt,platform)
            points.append([state.x,state.north,state.speed_knots,state.heading_deg])
        if platform is None and state!=base:raise ValueError('single-curve case changed')
        cases.append(dict(initial=asdict(src),controls=asdict(ctrl),dt=dt,steps=steps,platform=platform))
        expected.append(points)
        if platform is not None:
            nominal_differences.append(dict(gear=gear,rudder=rudder,initial_kn=initial_speed,platform_kn=platform[1],
                endpoint_difference_m=1000*math.hypot(state.x-base.x,state.north-base.north)))
    program="""
    const fs=require('fs'),r=JSON.parse(fs.readFileSync(0,'utf8'));
    const m=require(r.module).createDynamics(r.bundle);
    process.stdout.write(JSON.stringify(r.cases.map(c=>{
      let s=c.initial;const trace=[];
      for(let i=0;i<c.steps;i++){s=m.advance(s,c.controls,c.dt,c.platform);trace.push([s.x,s.north,s.speed_knots,s.heading_deg]);}
      return trace;
    })));
    """
    other=json.loads(subprocess.run(['node','-e',program],input=json.dumps(dict(module=str(DRAFT/'shared_motion.js'),bundle=bundle,cases=cases)),
                                    text=True,capture_output=True,check=True).stdout)
    errors=[0.,0.,0.]
    for a,b in zip(expected,other,strict=True):
        for x,y in zip(a,b,strict=True):
            errors=[max(errors[0],1000*math.hypot(x[0]-y[0],x[1]-y[1])),
                    max(errors[1],abs(x[2]-y[2])),max(errors[2],abs((x[3]-y[3]+180)%360-180))]
    if any(e>1e-8 for e in errors):raise ValueError(errors)
    result=dict(cases=len(cases),steps=len(cases)*64,max_errors=dict(zip(('position_m','speed_kn','heading_deg'),errors)),
                active_cases=nominal_differences,unchanged_controls=len(cases)-len(nominal_differences),
                scope='Offline kernel only; clearance reductions and JS steeringProposal not yet verified.')
    (ROOT/'output/wp-reports/WP6-platform-kernel.json').write_text(json.dumps(result,indent=2))
    print(len(cases),errors,max(r['endpoint_difference_m'] for r in nominal_differences))


if __name__=='__main__':run()
