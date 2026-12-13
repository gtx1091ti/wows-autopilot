"""Drive the candidate island host with an actual spawn frame, v8 plant and memory keys."""
import argparse,copy,hashlib,json,math,tempfile
from dataclasses import replace
from datetime import datetime,timezone
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.run_island_training import IslandRun,IslandWorker,terrain_evidence
from tests.test_island_training_host import MemoryInput
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.control_rollout import MotionState
from wows_autopilot.static_map_dimensions import load_default_static_maps

def exercise(spec,idx):
    design=json.loads(spec.read_bytes())
    folder=ROOT/'evidence/telemetry/trials'/design['capture_id']
    with (folder/'probe-journal-full.jsonl').open(encoding='utf8') as stream:frame=json.loads(next(stream))
    world=WorldBuilder(static_maps=load_default_static_maps()).build(frame,datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc))
    ship=next(s for s in world.ships if s.own);plan=json.loads((folder/'plan.json').read_bytes())
    trial={**design['routes'][idx],'spawn':design['spawn'],'geometry':json.loads((folder/'actual-map.json').read_bytes())['report']['frozen_map_identity']}
    plan.update(work_package='WP2b',terrain_trial=trial,active_seconds=120)
    wmap=design['public_map'];width,height=wmap['widthKm'],wmap['heightKm']
    digest=hashlib.sha256((ROOT/'wows_autopilot/battle_director.js').read_bytes()).hexdigest()
    result=[]
    with tempfile.TemporaryDirectory() as td:
        worker=IslandWorker(Path(td),candidate_hash=digest);io=MemoryInput();clock=[100.]
        try:
            host=IslandRun(plan,frame,world,worker,io,clock=lambda:clock[0])
            state=MotionState(ship.map_xy[0]*width,(1-ship.map_xy[1])*height,ship.heading_degrees,0,0,0,0)
            recovery=None
            for i in range(480):
                t=i*.5;clock[0]=100.+t
                own=replace(ship,map_xy=(state.x/width,1-state.north/height),metric_xz_km=(state.x,state.north),heading_degrees=state.heading_deg)
                w=replace(world,ships=(own,),sequence=world.sequence+i,game_clock=world.game_clock+t,speed_knots=state.speed_knots,
                          telegraph=io.controls.telegraph,rudder_command=io.controls.rudder,rudder_radians=state.rudder_fraction*math.pi/6)
                f=copy.deepcopy(frame);f.update(sequence=w.sequence,game_clock=w.game_clock);f['probe_sampling']['capture_elapsed_wall_seconds']=t
                for ent in f['components']['global']['cruise']:
                    v=ent['data']
                    if v['type']==0:v.update(state=w.telegraph,value=w.speed_knots)
                    if v['type']==1:v.update(state=w.rudder_command,value=w.rudder_radians)
                if t<120:result.append(host.step(w,f))
                else:
                    recovery=host.stop_step(w,f)
                    if recovery['stopped_observed']:break
                state=host.model.advance(state,io.controls,.5)
            return dict(capture=folder.name,route=trial,trace=result,trigger=terrain_evidence(result),indices=sorted(host.indices),
                        recovery=recovery,inputs=[e['kind'] for e in host.gate.input_events],digest=digest)
        finally:worker.close()

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('spec',type=Path);p.add_argument('index',type=int);args=p.parse_args()
    r=exercise(args.spec,args.index)
    (args.spec.parent/f'host-{args.index}.json').write_text(json.dumps(r,indent=2),encoding='utf8')
    print(r['trigger'],r['indices'],r['recovery']['state'])
