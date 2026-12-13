"""Live structured-state -> direct control-program simulation, without UI input."""
import json,sys,time
from pathlib import Path
from math import degrees,sin,cos,radians
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder,component_rows
from wows_autopilot.control_rollout import MotionParameters,MotionState,Controls,ControlRolloutPlanner
SOURCE=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe/snapshot.json')
params=MotionParameters(**json.loads((ROOT/'output/motion-response-fit.json').read_text())['parameters'])
arena=json.loads((ROOT/'output/north-arena/manifest.json').read_text())
mask=np.load(ROOT/'output/north-arena/blocked.npy')
builder=WorldBuilder();frames=[]
for _ in range(12):
    try:frame=json.loads(SOURCE.read_text())
    except json.JSONDecodeError:time.sleep(.1);continue
    if frames and frame['sequence']==frames[-1][0]['sequence']:time.sleep(.2);continue
    world=builder.build(frame);frames.append((frame,world))
    if len(frames)>=2:break
    time.sleep(.6)
if len(frames)!=2:raise RuntimeError('two fresh observations required')
frame,world=frames[-1];old_frame,old=frames[0]
info=component_rows(frame,'battleInfo')[0]
if world.map_name!=arena['map'] or info['scenario']!=arena['scenario'] or frame['game_version'].split(',')[-1]!=arena['build']:
    raise RuntimeError('terrain calibration does not match current map/scenario/build')
own=next(s for s in world.ships if s.own);previous=next(s for s in old.ships if s.own)
width,height=arena['width_km'],arena['height_km']
dt=world.game_clock-old.game_clock
if not 0<dt<2 or own.map_xy is None or own.heading_degrees is None or world.speed_knots is None:
    raise RuntimeError('motion observation incomplete')
rate=((own.heading_degrees-previous.heading_degrees+180)%360-180)/dt
velocity=own.metric_velocity_xz_km_s
if velocity is None:raise RuntimeError('measured physical velocity required for control rollout')
heading=radians(own.heading_degrees)
along_heading=velocity[0]*sin(heading)+velocity[1]*cos(heading)
motion_speed=along_heading/params.km_per_second_per_knot
if not -20<=motion_speed<=45:raise RuntimeError('position-derived speed inconsistent with ship envelope')
state=MotionState(own.map_xy[0]*width,(1-own.map_xy[1])*height,own.heading_degrees,motion_speed,
                  world.rudder_radians/(np.pi/6),rate)
current=Controls(world.telegraph,world.rudder_command)
objectives=[c['map_position']['position'] for c in component_rows(frame,'capturePoint')
            if c.get('active') and 'position' in c.get('map_position',{})]
if not objectives:raise RuntimeError('no current tactical objective')
objective=min(((c['x']*width,(1-c['y'])*height) for c in objectives),key=lambda p:(p[0]-state.x)**2+(p[1]-state.north)**2)
contacts=[]
for s in world.ships:
    if s.team_id==own.team_id or not s.alive or s.map_xy is None:continue
    vel=s.map_velocity_xy
    contacts.append({'x':s.map_xy[0]*width,'north':(1-s.map_xy[1])*height,'kind':s.kind,
                     'vx':vel[0]*width if vel else 0,'vn':-vel[1]*height if vel else 0,'torpedo_capable':None})
def blocked(x,north):
    if not 0<=x<width or not 0<=north<height:return True
    return bool(mask[min(mask.shape[0]-1,int((1-north/height)*mask.shape[0])),int(x/width*mask.shape[1])])
decision=ControlRolloutPlanner(params).decide(state,current,objective,contacts,blocked)
report={'source':'live telemetry and measured motion model','sequence':world.sequence,'utc':frame['utc'],
        'initial_velocity_source':'native position differences, projected onto ship heading',
        'hud_speed_knots_for_crosscheck':world.speed_knots,
        'initial':state.__dict__,'current_controls':current.__dict__,'objective_km':objective,
        'decision':decision,'uses_astar_route':False,'game_inputs_sent':0,
        'scope':'closed-loop decision candidate only; execution and full combat model not yet connected'}
(ROOT/'output/live-control-rollout.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
