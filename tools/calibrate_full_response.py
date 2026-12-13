"""Supervised high-speed step experiment with structured feedback and stop recovery.

This records system response, not an autonomous tactical controller.
"""
import argparse,json,sys,time
from pathlib import Path
from datetime import datetime,timezone
from math import hypot
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder,component_rows
from wows_autopilot.control_rollout import Controls
from wows_autopilot.control_feedback import ControlFeedback
from wows_autopilot.windows_input import BoundedInput,Win32Backend,WindowBinding

SOURCE=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe/snapshot.json')
parser=argparse.ArgumentParser();parser.add_argument('--right-holdout',action='store_true');args=parser.parse_args()
OUTPUT=ROOT/('evidence/telemetry/north-full-right-holdout.json' if args.right_holdout else 'evidence/telemetry/north-full-response.json')
arena=json.loads((ROOT/'output/north-arena/manifest.json').read_text())
mask=np.load(ROOT/'output/north-arena/blocked.npy')
builder=WorldBuilder();context=None;last_sequence=None;samples=[];actions=[];failure=None;stopped=False
def read(safe=True):
    global context,last_sequence
    deadline=time.monotonic()+2
    while time.monotonic()<deadline:
        try:f=json.loads(SOURCE.read_text())
        except json.JSONDecodeError:time.sleep(.05);continue
        if f['sequence']==last_sequence:time.sleep(.05);continue
        w=builder.build(f);own=next(s for s in w.ships if s.own)
        info=component_rows(f,'battleInfo')[0]
        key=(f['session'],f['battle_serial'],f['game_version'],info['mapName'],info['scenario'])
        if context is None:context=key
        if key!=context or info['battleType']!='TrainingBattle' or info['mapName']!=arena['map'] or info['scenario']!=arena['scenario']:
            raise RuntimeError('training context changed')
        if f['game_version'].split(',')[-1]!=arena['build']:raise RuntimeError('map build mismatch')
        last_sequence=f['sequence'];x=own.map_xy[0]*arena['width_km'];north=(1-own.map_xy[1])*arena['height_km']
        if safe:
            if not 22<x<30 or not 33.5<north<(44 if args.right_holdout else 39.5):raise RuntimeError('leaving verified open-water rectangle')
            if any(s.team_id!=own.team_id for s in w.ships):raise RuntimeError('enemy contact during calibration')
            if mask[int((1-north/arena['height_km'])*mask.shape[0]),int(x/arena['width_km']*mask.shape[1])]:
                raise RuntimeError('terrain constraint')
        sample={'sequence':f['sequence'],'utc':f['utc'],'game_clock':w.game_clock,
                'position':f['own_ship']['position'],'map_xy':{'x':own.map_xy[0],'y':own.map_xy[1]},
                'heading_degrees':own.heading_degrees,'speed':w.speed_knots,'telegraph':w.telegraph,
                'rudder_command':w.rudder_command,'rudder':w.rudder_radians,
                'metric_velocity':own.metric_velocity_xz_km_s,'native_unit_km':w.native_unit_km}
        samples.append(sample)
        return w,sample,Controls(w.telegraph,w.rudder_command)
    raise RuntimeError('no fresh telemetry')

w,initial,current=read()
if current!=Controls(0,0) or abs(w.speed_knots)>.05:raise RuntimeError('requires stationary neutral ship')
heading_ok=310<initial['heading_degrees']<330 if args.right_holdout else 155<initial['heading_degrees']<175
if not heading_ok:raise RuntimeError('heading outside inspected experimental setup')
io=BoundedInput(Win32Backend(WindowBinding(**json.loads((ROOT/'evidence/live-window.json').read_text()))))
feedback=ControlFeedback();start=time.monotonic()
def command(current,desired,sample,feedback,phase):
    key=feedback.next_key(current,desired,sample['sequence'],time.monotonic())
    sample['phase']=phase;sample['desired']={'telegraph':desired.telegraph,'rudder':desired.rudder}
    if key:
        io.key_pulse(key)
        actions.append({'sequence':sample['sequence'],'key':key,'phase':phase,'wall_time':time.time()})
    return key
try:
    while time.monotonic()-start<80:
        io.check();w,s,current=read();elapsed=time.monotonic()-start
        desired=Controls(4,0 if elapsed<20 or elapsed>=70 else 2 if args.right_holdout else -2)
        phase='accelerate' if elapsed<20 else ('full_right' if args.right_holdout else 'full_left') if elapsed<70 else 'center'
        command(current,desired,s,feedback,phase)
        if int(elapsed)%10==0:print(json.dumps({'phase':phase,'elapsed':round(elapsed,1),'speed':w.speed_knots,'heading':s['heading_degrees']}),flush=True)
        time.sleep(.25)
except Exception as error:failure=str(error)
finally:
    try:
        recovery=ControlFeedback();deadline=time.monotonic()+120
        while time.monotonic()<deadline:
            io.check();w,s,current=read(safe=False);command(current,Controls(0,0),s,recovery,'stop')
            if current==Controls(0,0) and abs(w.speed_knots)<.05:stopped=True;break
            time.sleep(.25)
        if not stopped:failure=(failure+'; ' if failure else '')+'stop confirmation timed out'
    except Exception as error:failure=(failure+'; ' if failure else '')+'recovery: '+str(error)
    OUTPUT.write_text(json.dumps({'context':context,'initial':initial,'samples':samples,'actions':actions,
                                  'failure':failure,'stopped_verified':stopped},indent=2))
print(json.dumps({'samples':len(samples),'failure':failure,'stopped_verified':stopped,'last':samples[-1]},indent=2))
