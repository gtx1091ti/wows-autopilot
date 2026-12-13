"""Bounded supervised closed-loop trial, restricted to inspected North open water.

The planner chooses controls anew from telemetry; no A* route is consumed.
This is a test harness, not the unattended daily-play entry point.
"""
import argparse,json,sys,time
from pathlib import Path
from math import sin,cos,radians,hypot,pi
from dataclasses import asdict
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder,component_rows
from wows_autopilot.control_rollout import MotionParameters,MotionState,Controls,ControlRolloutPlanner,step
from wows_autopilot.control_feedback import ControlFeedback
from wows_autopilot.motion_observer import MotionObserver
from wows_autopilot.windows_input import BoundedInput,Win32Backend,WindowBinding

parser=argparse.ArgumentParser();parser.add_argument('--execute',action='store_true');parser.add_argument('--seconds',type=int,default=30)
parser.add_argument('--objective-offset-km',type=float,nargs=2,metavar=('EAST','NORTH'))
parser.add_argument('--output',type=Path,default=ROOT/'output/closed-loop-trial.json')
args=parser.parse_args()
if not 5<=args.seconds<=40:raise ValueError('trial duration must be 5..40 seconds')
SOURCE=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe/snapshot.json')
profile=json.loads((ROOT/'output/live-motion-profile.json').read_text())
params=MotionParameters(**profile['parameters'])
arena=json.loads((ROOT/'output/north-arena/manifest.json').read_text());width,height=arena['width_km'],arena['height_km']
if profile['build']!=arena['build']:raise RuntimeError('motion profile build mismatch')
mask=np.load(ROOT/'output/north-arena/blocked.npy');builder=WorldBuilder();previous=None;context=None
observer=MotionObserver(params,width,height)
def observe(safety_checks=True):
    global previous,context
    for _ in range(20):
        try:f=json.loads(SOURCE.read_text())
        except json.JSONDecodeError:time.sleep(.05);continue
        if previous and f['sequence']==previous[0]['sequence']:time.sleep(.1);continue
        w=builder.build(f);own=next(s for s in w.ships if s.own);info=component_rows(f,'battleInfo')[0]
        key=(f['session'],f['battle_serial'])
        if context is None:context=key
        if key!=context or info['battleType']!='TrainingBattle' or info['mapName']!=arena['map'] or info['scenario']!=arena['scenario']:
            raise RuntimeError('trial context mismatch')
        if f['game_version'].split(',')[-1]!=arena['build']:raise RuntimeError('build mismatch')
        if not own.map_xy or (safety_checks and (not .46<own.map_xy[0]<.56 or not .18<own.map_xy[1]<.28)):
            raise RuntimeError('outside inspected trial water')
        if safety_checks and any(s.team_id!=own.team_id for s in w.ships):raise RuntimeError('enemy contact: calibration trial ends')
        current=Controls(w.telegraph,w.rudder_command)
        if safety_checks and (current.telegraph not in (0,1) or current.rudder not in (-1,0,1)):raise RuntimeError('control outside trial envelope')
        observed_icons=sorted(v['iconPath'] for v in f['own_ship']['loadout']['modernizations'])
        expected_icons=sorted(v['source'] for v in profile['resolved_equipment'] if v['kind']=='modernization')
        if observed_icons!=expected_icons:raise RuntimeError('equipment differs from compiled model')
        if f['own_ship']['parameter_binding']['parameter_id']!=profile['ship_parameter_id']:
            raise RuntimeError('ship identity differs from motion profile')
        observed_flags=sorted(v['id'] for v in f['own_ship']['loadout']['signals'] if v is not None)
        expected_flags=sorted(v['id'] for v in profile['resolved_equipment'] if v['kind']=='signal')
        observed_skills=sorted(s['name'] for row in f['own_ship']['loadout']['commander_skills'] for s in row if s['isLearned'])
        if observed_flags!=expected_flags or observed_skills!=sorted(profile['learned_skills']):
            raise RuntimeError('flags or learned skills differ from motion profile')
        state,current=observer.update(w)
        if safety_checks and not -2<state.speed_knots<15:raise RuntimeError('physical speed outside calibration envelope')
        previous=(f,w,own)
        return f,w,state,current
    raise RuntimeError('no new telemetry frame')

def blocked(x,north):
    if not 0<=x<width or not 0<=north<height:return True
    return bool(mask[min(mask.shape[0]-1,int((1-north/height)*mask.shape[0])),int(x/width*mask.shape[1])])

f,w,state,current=observe()
if current!=Controls(0,0) or abs(w.speed_knots)>.05:raise RuntimeError('trial requires stopped neutral ship')
objectives=[v['map_position']['position'] for v in component_rows(f,'capturePoint') if v.get('active') and 'position' in v.get('map_position',{})]
objective=min(((v['x']*width,(1-v['y'])*height) for v in objectives),key=lambda p:hypot(p[0]-state.x,p[1]-state.north))
if args.objective_offset_km:
    if hypot(*args.objective_offset_km)>3:raise ValueError('test objective offset exceeds 3 km')
    objective=(state.x+args.objective_offset_km[0],state.north+args.objective_offset_km[1])
    if blocked(*objective):raise ValueError('test objective is not open water')
io=BoundedInput(Win32Backend(WindowBinding(**json.loads((ROOT/'evidence/live-window.json').read_text())))) if args.execute else None
planner=ControlRolloutPlanner(params);feedback=ControlFeedback();rows=[];cleanup=[];failure=None;stopped_verified=False
start=time.monotonic();last_prediction=None
domain=tuple(Controls(t,r) for t in (0,1) for r in (-1,0,1))
try:
    while time.monotonic()-start<args.seconds:
        if io:io.check()
        f,w,state,current=observe()
        error=None
        if last_prediction:
            old_state,old_controls,old_clock=last_prediction
            elapsed=w.game_clock-old_clock;predicted=old_state
            while elapsed>1e-9:
                dt=min(.25,elapsed);predicted=step(predicted,old_controls,params,dt);elapsed-=dt
            error=hypot(state.x-predicted.x,state.north-predicted.north)*1000
            if error>150:raise RuntimeError('prediction residual exceeds trial tolerance')
        decision=planner.decide(state,current,objective,blocked=blocked,control_domain=domain)
        desired=Controls(**decision['control'])
        if decision['score'][0]>0:raise RuntimeError('all available control programs predict collision')
        key=feedback.next_key(current,desired,f['sequence'],time.monotonic()) if io else None
        if key:io.key_pulse(key)
        rows.append({'sequence':f['sequence'],'game_clock':w.game_clock,'actual':asdict(state),'current':asdict(current),
                     'desired':asdict(desired),'key_sent':key,'prediction_error_m':error,'score':decision['score'],
                     'hud_speed_knots':w.speed_knots,'pending_acknowledgment':feedback.pending is not None})
        last_prediction=(state,desired if not feedback.pending else current,w.game_clock)
        time.sleep(.5)
except Exception as error:
    failure=str(error)
finally:
    if io:
        try:
            recovery=ControlFeedback();deadline=time.monotonic()+60
            while time.monotonic()<deadline:
                f,w,state,current=observe(safety_checks=False);key=recovery.next_key(current,Controls(0,0),f['sequence'],time.monotonic())
                if key:io.key_pulse(key)
                cleanup.append({'sequence':f['sequence'],'telegraph':current.telegraph,'rudder':current.rudder,
                                'speed_knots':w.speed_knots,'key_sent':key})
                if current==Controls(0,0) and abs(w.speed_knots)<.05:
                    stopped_verified=True;break
                time.sleep(.5)
            if not stopped_verified:cleanup.append({'error':'stop confirmation timed out'})
        except Exception as error:cleanup.append({'error':str(error)})
    report={'execute_requested':args.execute,'rows':rows,'cleanup':cleanup,'failure':failure,
            'stopped_verified':stopped_verified,'objective_km':objective,'parameters':asdict(params),
            'uses_astar_route':False,'test_scope':'North inspected open water, quarter-speed/half-rudder only',
            'full_combat_verified':False}
    args.output.write_text(json.dumps(report,indent=2))
print(json.dumps({'decision_count':len(rows),'input_count':sum(r['key_sent'] is not None for r in rows),
                  'failure':failure,'cleanup_last':cleanup[-1] if cleanup else None,
                  'stopped_verified':stopped_verified,'full_combat_verified':False},indent=2))
