"""Offline training host: actual strategy worker, execution guard and receipt arbiter."""
from dataclasses import asdict,replace
from datetime import datetime,timedelta,timezone
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
ROOT=Path(__file__).resolve().parents[1]
STAGE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(STAGE))
from tools.run_shore_measurement import ShoreMeasurement
from tools.rehearse_formal_shore import SimulatedInput
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.control_rollout import MotionState
from wows_autopilot.navigation_receipts import after_key
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.world_state import WorldBuilder

class DelayedNavigation(SimulatedInput):
    def __init__(self,delay):
        super().__init__();self.delay=delay;self.pending=None
    def key_pulse(self,key,duration=.06,before_press=None):
        if before_press:before_press()
        if self.pending:raise ValueError('second command before simulated ACK')
        self.pending=(self.now+self.delay,key);self.keys.append((self.now,key))
    def advance(self,t):
        self.now=t
        if self.pending and t>=self.pending[0]:
            self.current=after_key(self.current,self.pending[1]);self.pending=None

def run(origin,delay,stretch):
    cap=ROOT/'evidence/telemetry/trials/wp6-s2-shards-20261207T064810Z'
    plan=json.loads((cap/'plan.json').read_bytes())
    plan.update(active_seconds=600,formal_navigation_inputs=600,
                spawn=dict(plan['spawn'],radius_km=.08,heading_tolerance_deg=1.01))
    builder=WorldBuilder(static_maps=load_default_static_maps());model,_=load_shared_motion(STAGE)
    io=DelayedNavigation(delay)
    with (cap/'probe-journal-full.jsonl').open(encoding='utf8') as fp:f=json.loads(next(fp))
    utc0=datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc);first=f['sequence'];g0=f['game_clock']
    own_id=f['own_ship']['uiId']
    x,n=plan['spawn']['x']-21,plan['spawn']['north']-21
    s=MotionState(x+origin[0],n+origin[1],135+origin[2],0,0,0,0)
    goal=dict(x=-3,n=-5,arrival='stop');p=None;trace=[];braking=False;settled=0;reason=None;last_leg=None;peak_along=0.
    try:
        with TemporaryDirectory() as tmp:
            for tick in range(2401):
                t=tick*.25;io.advance(t)
                if tick%2==0:
                    utc=utc0+timedelta(seconds=t)
                    f.update(sequence=first+tick//2,game_clock=g0+t,utc=str(utc.replace(tzinfo=None)))
                    f['probe_sampling']['capture_elapsed_wall_seconds']=t
                    pos=dict(x=s.x/.03,z=s.north/.03,y=0.)
                    f['own_ship']['position']=pos
                    for ship in f['visible_ships']:
                        if ship['uiId']==own_id:ship['position']=pos
                    mp=f['components']['visible_entities'][str(own_id)]['mapPosition']
                    mp.update(position=dict(x=.5+s.x/42,y=.5-s.north/42),yaw=math.radians(s.heading_deg))
                    for r in f['components']['global']['cruise']:
                        u=r['data']
                        if u['type']==0:u.update(state=io.current.telegraph,value=s.speed_knots)
                        if u['type']==1:u.update(state=io.current.rudder,value=s.rudder_fraction*math.pi/6)
                    world=builder.build(f,utc)
                    if p is None:
                        trial=ShoreMeasurement(plan,Path(tmp),world,f,SimpleNamespace(width=1920,height=1080),io,clock=lambda:io.now)
                        p=trial.pilot;p.provider.set_terminal_destination(goal)
                    p.observe(world);p.gate.observe(world,f,world.game_clock,t)
                    d=p.loop.prepare(f,t,utc,planning_only=True,motion_sample=p.sample)
                    p.gate.accept(d)
                    action=p.loop.execute(d,p.io,t,current_world=world,current_frame=f,allow_navigation=True,
                                          allow_auxiliary=False,allow_secondary_lock=False)
                    nav=d['navigation'];proposal=d['foundation']['proposal']
                    if last_leg is None:
                        route=proposal['strategy']['navigation']['route']
                        last_leg=route[-2] if len(route)>1 else dict(x=s.x,n=s.north)
                    stop=(proposal.get('strategy',{}).get('terminalArrival') or {}).get('reason')
                    brake=proposal['execution'].get('terminalBrake')
                    proof=nav.get('latest_execution_validation') or {}
                    braking=braking or bool(brake)
                    distance=math.hypot(s.x-goal['x'],s.north-goal['n'])
                    trace.append(dict(t=t,x=s.x,n=s.north,hull=s.heading_deg,speed=s.speed_knots,controls=asdict(io.current),
                        helm=s.rudder_fraction,target_distance=distance,phase=stop,
                        diag=(proposal.get('strategy',{}).get('terminalArrival') or {}).get('diag'),
                        order=nav['control'],hazards=[h['kind'] for h in proof.get('hazards',[])],
                        terminal_check=(proof.get('terminal_terrain') or {}).get('reason'),key=(action or {}).get('key'),
                        strategic_guard=(proposal['strategy'].get('navigationGuard') or {}).get('reason'),
                        waypoint=(proposal['strategy'].get('navigation') or {}).get('waypoint'),
                        route_size=len((proposal['strategy'].get('navigation') or {}).get('route',[]))))
                    if distance<2 and not braking:
                        trace[-1]['motion_for_stop']=dict(p.provider.worker.steering_context['initial'])
                    if brake and proof.get('terminal_terrain',{}).get('allowed') is False:
                        trace[-1].update(estimated_motion=asdict(d['motion']),brake=brake,
                                       rejected=proof['terminal_terrain'])
                    if (brake and proof.get('allowed') and distance<=.075 and io.pending is None and
                            io.current.telegraph==io.current.rudder==0 and abs(s.speed_knots)<.05 and abs(s.rudder_fraction)<.025):
                        settled+=1
                        if settled>=2:reason='stopped';break
                    else:settled=0
                if last_leg is not None:
                    dx,dn=goal['x']-last_leg['x'],goal['n']-last_leg['n']
                    projection=1000*((s.x-goal['x'])*dx+(s.north-goal['n'])*dn)/math.hypot(dx,dn)
                    peak_along=max(peak_along,projection)
                # Apply timing stress only during the commanded terminal braking segment.
                factor=stretch if braking else 1
                new=model.advance(s,io.current,.25/factor)
                s=replace(new,x=s.x+(new.x-s.x)*factor,north=s.north+(new.north-s.north)*factor)
    except Exception as e:reason=repr(e)
    finally:
        if p:p.close()
    along=None
    if last_leg is not None:
        dx,dn=goal['x']-last_leg['x'],goal['n']-last_leg['n']
        along=1000*((s.x-goal['x'])*dx+(s.north-goal['n'])*dn)/math.hypot(dx,dn)
    return dict(reason=reason or 'horizon',origin=origin,delay=delay,stretch=stretch,rows=trace,
                along_m=along,peak_along_m=max(peak_along,along or 0),inputs=io.keys)
if __name__=='__main__':
    origin=json.loads(sys.argv[1]);delay=float(sys.argv[2]);stretch=float(sys.argv[3])
    out=run(origin,delay,stretch);path=Path(sys.argv[4]);path.write_text(json.dumps(out,separators=(',',':')))
    print(out['reason'],len(out['rows']),out['rows'][-1] if out['rows'] else None)
