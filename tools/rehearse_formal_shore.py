"""Exercise the production decision and guarded execution chain with simulated actuators."""
from dataclasses import replace
from datetime import datetime,timedelta,timezone
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.run_shore_measurement import ShoreMeasurement,check_frame
from tools.shore_contact_response import ContactResponse
from wows_autopilot.control_rollout import MotionState,Controls
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.navigation_receipts import after_key
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.static_map_dimensions import load_default_static_maps


class SimulatedInput:
    def __init__(self):
        self.current=Controls(0,0);self.keys=[];self.cancel=Event();self.now=0.
    def check(self):pass
    def release_all(self):pass
    def key_pulse(self,key,duration=.06,before_press=None):
        if before_press:before_press()
        self.current=after_key(self.current,key);self.keys.append((self.now,key))


def rehearse(dx=0.,dn=0.,yaw=0.,*,warning_only=False,no_warning=False):
    archive=ROOT/'evidence/telemetry/trials/island-host-smoke-20261207T003815Z'
    with (archive/'probe-journal-full.jsonl').open(encoding='utf8') as fp:
        f=json.loads(next(fp))
    start=datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc)
    clock=f['game_clock'];first=f['sequence'];provenance='synthetic-shore-control-chain'
    limits=dict(id=provenance,purpose='full_battle_training',wall_seconds=800,samples=1600)
    plan=dict(capture_id=provenance,build='13699633',scenario='domination_3point',active_seconds=530,
              approach_inputs=8,formal_navigation_inputs=20,capture_limits=dict(limits,start_when='battle_active'),
              site_file='output/wp-reports/WP6-reversible-shore.json',
              spawn=dict(x=24,north=39,heading=180,radius_km=.08,heading_tolerance_deg=1.01),
              map_identity=json.loads((archive/'actual-map.json').read_bytes())['receipt']['frozen_map_identity'])
    f['probe_sampling']['capture_limits']=limits
    model,_=load_shared_motion(ROOT);builder=WorldBuilder(static_maps=load_default_static_maps())
    io=SimulatedInput();state=MotionState(dx,15+dn,180+yaw,0,0,0,0)
    contact=None;response=None;trial=None;proofs=[];blocked=[];stopped=False
    with TemporaryDirectory() as scratch:
        try:
            for tick in range(1301):
                t=tick*.5;io.now=t;utc=start+timedelta(seconds=t)
                f.update(sequence=first+tick,game_clock=clock+t,utc=str(utc.replace(tzinfo=None)))
                f['probe_sampling']['capture_elapsed_wall_seconds']=t
                pos=dict(x=state.x/.03,z=state.north/.03,y=0.)
                f['own_ship']['position']=pos;f['visible_ships'][0]['position']=pos
                mp=f['components']['visible_entities'][str(f['own_ship']['uiId'])]['mapPosition']
                mp.update(position=dict(x=.5+state.x/48,y=.5-state.north/48),yaw=math.radians(state.heading_deg))
                for entry in f['components']['global']['cruise']:
                    d=entry['data']
                    if d['type']==0:d.update(state=io.current.telegraph,value=state.speed_knots)
                    if d['type']==1:d.update(state=io.current.rudder,value=state.rudder_fraction*math.pi/6)
                if trial:
                    a=math.radians(state.heading_deg);tx,tn=trial.site['nominal_xy']
                    ahead=(tx-state.x)*math.sin(a)+(tn-state.north)*math.cos(a)
                    if not warning_only and t>250 and contact is None and ahead<.1:contact=t
                warn=(contact is not None and not no_warning) or warning_only and 315<=t<316
                f['components']['global']['collisionDanger']=[dict(entity_id=f['own_ship']['uiId'],data=dict(state=4))] if warn else []
                check_frame(plan,f);w=builder.build(f,utc)
                if trial is None:
                    trial=ShoreMeasurement(plan,Path(scratch),w,f,SimpleNamespace(width=1920,height=1080),io,clock=lambda:io.now)
                if not trial.terminal:
                    row=trial.step(w,f,utc)
                    if 'formal' in row:
                        note=row['formal']
                        if note['action']:proofs.append(note)
                        if note['state']=='withheld':blocked.append((w.sequence,note.get('pulse_proof')))
                if trial.terminal:
                    stopped=trial.stop_step(w,f)['stopped_observed']
                    if stopped:break
                if contact is not None:
                    if response is None:
                        response=ContactResponse(model,state,'22_tierra_del_fuego',trial.map,
                                                 trial.map_report['drawRect'],trial.site['nominal_xy'])
                    state=response.advance(io.current,.5)
                else:state=model.advance(state,io.current,.5)
            return dict(stopped=stopped,elapsed=t,terminal=trial.terminal,failure=trial.failure,
                        origin=[dx,dn,yaw],inputs=io.keys,contact=trial.contact,departure=trial.departure,handoff=trial.handoff,
                        formal_actions=proofs,guard_denials=blocked,stop=trial.stop.status() if trial.stop else None)
        finally:
            if trial:trial.pilot.close()


if __name__=='__main__':
    r=rehearse()
    (ROOT/'output/wp-reports/WP6-shore-production-rehearsal.json').write_text(json.dumps(r,indent=2))
    print(r['stopped'],r['terminal'],r['failure'],r['elapsed'],len(r['formal_actions']),len(r['guard_denials']))
