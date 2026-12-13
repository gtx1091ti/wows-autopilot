"""Closed-loop Shards shoreline fixture with the real archive crop and synthetic passive opponent."""
from dataclasses import replace
from datetime import datetime,timedelta,timezone
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.rehearse_formal_shore import SimulatedInput
from tools.shore_contact_response import ContactResponse
from tools.run_shore_measurement import ShoreMeasurement,check_frame
from wows_autopilot.control_rollout import MotionState
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.static_map_dimensions import load_default_static_maps

def rehearse(origin,site,variant='nominal'):
    p=ROOT/'output/wp-reports';site_path=p/site
    selected=json.loads(site_path.read_bytes())['selected']
    archive=ROOT/'evidence/telemetry/trials/director-training-20261206T200802Z'
    with (archive/'probe-journal-full.jsonl').open(encoding='utf8') as fp:f=json.loads(next(fp))
    # Archived reference used an unarmed destroyer. Substitute the planned idle bot
    # only in this factory-created test roster, never in any live observation.
    own=f['own_ship']['uiId']
    for r in f['roster_parameters']:
        if r['ui_id']!=own:r['binding']['parameter_id']=4276041424
    old=json.loads((ROOT/'output/wp-plans/WP6-shore-map-bound-reference/plan.json').read_bytes())
    geometry=json.loads((p/'WP3-Shards-proxy-route.json').read_bytes())
    ox,on=geometry['start'];dx,dn,yaw=origin
    limits=dict(id='synthetic-shards-shore',purpose='full_battle_training',wall_seconds=800,samples=1600)
    plan=dict(old,room=dict(old['room'],mapName='IDS_SPACES/23_SHARDS'),capture_id=limits['id'],
              capture_limits=dict(limits,start_when='battle_active'),site_file=site_path.relative_to(ROOT).as_posix(),
              map_identity=geometry['geometry'],spawn=dict(x=21+ox,north=21+on,heading=135,radius_km=.08,heading_tolerance_deg=1.01))
    f['probe_sampling']['capture_limits']=limits
    utc0=datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc);first=f['sequence'];g0=f['game_clock']
    model,_=load_shared_motion(ROOT);builder=WorldBuilder(static_maps=load_default_static_maps());io=SimulatedInput()
    s=MotionState(ox+dx,on+dn,135+yaw,0,0,0,0);subject=None;contact=None;response=None;stop=False
    with TemporaryDirectory() as temp:
        try:
            for tick in range(1301):
                t=tick*.5;utc=utc0+timedelta(seconds=t);io.now=t
                f.update(sequence=first+tick,game_clock=g0+t,utc=str(utc.replace(tzinfo=None)))
                f['probe_sampling']['capture_elapsed_wall_seconds']=t
                pos=dict(x=s.x/.03,z=s.north/.03,y=0)
                f['own_ship']['position']=pos
                for ship in f['visible_ships']:
                    if ship['uiId']==own:ship['position']=pos
                mp=f['components']['visible_entities'][str(own)]['mapPosition']
                mp.update(position=dict(x=.5+s.x/42,y=.5-s.north/42),yaw=math.radians(s.heading_deg))
                for row in f['components']['global']['cruise']:
                    d=row['data']
                    if d['type']==0:d.update(state=io.current.telegraph,value=s.speed_knots)
                    if d['type']==1:d.update(state=io.current.rudder,value=s.rudder_fraction*math.pi/6)
                tx,tn=selected['nominal_xy'];a=math.radians(s.heading_deg)
                ahead=(tx-s.x)*math.sin(a)+(tn-s.north)*math.cos(a)
                if contact is None and math.hypot(tx-s.x,tn-s.north)<.4 and ahead<.1:contact=t
                f['components']['global']['collisionDanger']=[dict(entity_id=own,data=dict(state=4))] if contact is not None else []
                check_frame(plan,f);world=builder.build(f,utc)
                if subject is None:subject=ShoreMeasurement(plan,Path(temp),world,f,SimpleNamespace(width=1920,height=1080),io,clock=lambda:io.now)
                if not subject.terminal:subject.step(world,f,utc)
                if subject.terminal and subject.stop_step(world,f)['stopped_observed']:
                    stop=True;break
                if contact is not None:
                    if variant=='clamped':
                        s=(replace(s,speed_knots=0.,engine_power=0.,yaw_rate_deg_s=0.)
                           if io.current.telegraph>=0 and t-contact<60 else model.advance(s,io.current,.5))
                    else:
                        if response is None:
                            response=ContactResponse(model,s,'23_Shards',subject.map,subject.map_report['drawRect'],
                                                     selected['nominal_xy'],variant)
                        s=response.advance(io.current,.5)
                else:s=model.advance(s,io.current,.5)
            return dict(origin=origin,stopped=stop,terminal=subject.terminal,failure=subject.failure,inputs=io.keys,
                        contact=subject.contact,handoff=subject.handoff)
        except ValueError as e:
            return dict(origin=origin,failure=str(e),elapsed=t,inputs=io.keys)
        finally:
            if subject:subject.pilot.close()

if __name__=='__main__':
    print(json.dumps(rehearse(json.loads(sys.argv[2]),sys.argv[1],sys.argv[3] if len(sys.argv)>3 else 'nominal')))
