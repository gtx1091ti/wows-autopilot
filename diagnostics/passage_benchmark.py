"""Closed-loop dry passage trial. No UI, processes for the game or input sender.

Run python diagnostics/passage_benchmark.py [case ...] to feed the actual
JS transit planner, independent helm receipts, Python actuator validator and
shared motion model. Only hull vs terrain is exercised here. Other vessels,
shells, camera commands, and the terminal parking controller are excluded.
"""
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
from math import hypot, pi, radians, sin
from pathlib import Path
import argparse
import json
import struct
import subprocess
import sys
from types import SimpleNamespace as NS

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.control_feedback import ParallelHelmFeedback, next_axis, helm_axis
from wows_autopilot.control_rollout import MotionState, Controls
from wows_autopilot.fleet_motion import resolve, effective_config, fleet_model, hull_capsule, replay_motion_model
from wows_autopilot.navigation_receipts import after_key
from wows_autopilot.navigation_validation import validate_navigation, steering_context
from wows_autopilot.terrain_field import TerrainBinding, capsule_clearance


def terrain(space,ship):
    entry=json.loads((ROOT/'output/wp-reports/WP14-packed-fields.json').read_bytes())[space]
    digest=entry['sha256']
    if len(digest)!=64 or not all(c in '0123456789abcdef' for c in digest):
        raise ValueError('invalid field identity')
    raw=(ROOT/'output/map-distance-fields/packed'/(digest+'.bin')).read_bytes()
    header=struct.Struct('<4sII6d32sId')
    magic,rows,cols,x0,n0,dx,dn,width,height,fid,_,_=header.unpack_from(raw)
    if magic!=b'WLF3' or sha256(raw).hexdigest()!=digest or fid.hex()!=entry['field_id']:
        raise ValueError('WLF3 field and expected map differ')
    axis,beam=hull_capsule(ship)
    raster=np.frombuffer(raw,dtype='<f4',count=rows*cols,offset=header.size).reshape(rows,cols)
    field=NS(field=raster,x0=x0,n0=n0,dx=dx,dn=dn,width=width,height=height,
             hull_samples=(np.linspace(-axis,axis,17),beam,axis/16))
    return TerrainBinding('field',field=field,field_id=fid.hex())


def play(case,client,delay=.15,period=1.,limit=260.):
    """Compare the staged proposal to actual validator receipts every half-second."""
    if not 0<delay<.5 or period not in (.5,1.,1.5):
        raise ValueError('expected delay in (0,.5) and 0.5, 1.0 or 1.5 s cadence')
    recipe=case['recipe']
    replay_motion_model(recipe)  # match the archived installation first
    ship=recipe['ship_parameter_id']
    base=resolve(ship,recipe['equipment'],hull=recipe['hull'],engine=recipe['engine'])
    model,bundle=fleet_model(effective_config(base,recipe['mobility']))
    binding=terrain(case['map'],ship)
    field=binding.field
    width,height=field.width,field.height
    goal=case['goal']
    arena=dict(mapName=case['map'],widthKm=width,heightKm=height,frame='centered_east_north_km',
               source='offline',calibrationId=binding.field_id,obstacles=[],searchWaypoints=[goal])
    axis,beam=hull_capsule(ship)
    proof=client(dict(space=case['map'],hull=dict(axis=axis,beam=beam),goal=goal,bundle=bundle))
    if proof['fieldId']!=binding.field_id:raise ValueError('different worker terrain')
    current=Controls(**case['controls'])
    if case['initial'] is not None:
        s=MotionState(**case['initial'])
    else:
        p=case['start']
        propulsion=model.parameters.propulsion
        s=MotionState(p['x']+width/2,p['n']+height/2,p['h'],p['v'],0.,0.,
            engine_power=propulsion.power_forward*(p['v']/propulsion.max_forward)**2,
            engine_previous_gear=current.telegraph)
    def pose(state):
        return state.x-width/2,state.north-height/2,state.heading_deg
    def remaining():
        return hypot(s.x-width/2-goal['x'],s.north-height/2-goal['n'])
    def advance(state,c,duration):
        while duration>1e-9:
            dt=min(.25,duration)
            state=model.advance(state,c,dt)
            duration-=dt
        return state
    feedback=ParallelHelmFeedback()
    evidence=Counter()
    path=[pose(s)]
    tick=0
    while tick<limit*2 and remaining()>.38:
        t=100.+tick*.5
        age=min(.055,delay)
        own=NS(own=True,team_id=1,alive=True,entity_id=1,parameter_id=ship,
               heading_degrees=s.heading_deg,map_xy=(s.x/width,1-s.north/height))
        world=NS(ships=[own],own_id=1,map_name=case['map'],source_session='dry',
            battle_serial=1,sequence=tick+1,game_clock=t,age_seconds=age,map_width_km=width,
            map_height_km=height,speed_knots=s.speed_knots,rudder_radians=s.rudder_fraction*pi/6,
            telegraph=current.telegraph,rudder_command=current.rudder,jammed_axes=frozenset())
        frame=dict(session='dry',schema=2,battle_serial=1,battle_started=True,game_clock=t,sequence=tick+1)
        binding.last_seq=tick+1
        if tick%int(period*2)==0:
            ctx=steering_context(world,frame,s,model.parameters,arena,[],t+age)
            if not ctx or ctx['existingHazards']:raise ValueError('invalid initial pose')
            request=client(dict(ctx,t=t))
            desired=Controls(**request['controls'])
            evidence[request['guard']]+=1
            evidence['wider_route']+=int(request['wide'])
        keys=feedback.keys(current,desired,tick+1,t+age)
        applied=current
        if keys:
            def approved(pulses):
                r=validate_navigation(world,frame,s,desired,model.parameters,arena,[],t+age,dynamics=model,
                    terrain_binding=binding,parallel_helm={'issue':pulses,'steps':pulses})
                if r.get('terrain_source')!='field' or r.get('field_id')!=binding.field_id:
                    raise ValueError('unbound field: '+str(r.get('hazards')))
                return r['allowed']
            accepted=keys if approved(keys) else []
            if len(keys)>1 and not accepted:
                for key in sorted(keys,key=lambda k:helm_axis(k)!=next_axis(current,desired)):
                    if approved([key]):
                        accepted=[key]
                        evidence['independent_only']+=1
                        break
            if not accepted:evidence['held']+=1
            for key in accepted:
                feedback.submitted(key,current,desired,tick+1,t+age)
                applied=after_key(applied,key)
                evidence['pulses']+=1
        s=advance(s,current,delay)
        path.append(pose(s))
        s=advance(s,applied,.5-delay)
        path.append(pose(s))
        current=applied
        tick+=1
    gap=float(capsule_clearance(field,path).min())
    return dict(case=case['label'],passed=remaining()<=.38,elapsed_s=tick*.5,remaining_km=round(remaining(),4),
                min_gap_m=round(gap*1000,1),tracking_ok=gap>=proof['trackingKm'],checks=dict(evidence))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cases',nargs='*')
    parser.add_argument('--delay',type=float,default=.15)
    parser.add_argument('--period',type=float,default=1.)
    args=parser.parse_args()
    cases=json.loads(Path(__file__).with_name('passage-cases.json').read_bytes())
    if set(args.cases)-{r['label'] for r in cases}:parser.error('unknown case')
    worker=Path(__file__).with_name('passage_worker.cjs')
    with subprocess.Popen(['node',str(worker)],cwd=ROOT,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,
                          encoding='utf8') as proc:
        def client(packet):
            proc.stdin.write(json.dumps(packet,allow_nan=False)+'\n')
            proc.stdin.flush()
            return json.loads(proc.stdout.readline())
        failed=False
        try:
            for case in cases:
                if args.cases and case['label'] not in args.cases:continue
                row=play(case,client,args.delay,args.period)
                failed|=not row['tracking_ok'] or not row['passed']
                print(json.dumps(row),flush=True)
        finally:
            proc.stdin.close()
        if proc.wait()!=0:raise RuntimeError('offline steering worker failed')
    return int(failed)


if __name__=='__main__':sys.exit(main())
