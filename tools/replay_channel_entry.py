"""Counterfactual entry feasibility at the missed battle-16 corner. Pure archived observations."""
import json,subprocess,sys
from pathlib import Path
from datetime import datetime,timezone
from dataclasses import asdict
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.island_training_binding import bind_island_navigation
from wows_autopilot.terrain_field import TerrainBinding,export_worker_field
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.motion_observer import MotionObserver
from wows_autopilot.motion_runtime import load_shared_motion

def main():
    folder=ROOT/'evidence/telemetry/trials/asymmetric-battle-20261209T132929210611Z'
    routes={}
    for line in (folder/'director-training.jsonl').open(encoding='utf8'):
        v=json.loads(line)
        if v.get('kind')=='director_strategy':
            p=v['proposal']
            if 3285<=p['issuedAt']<=3377:
                routes[p['sourceSequence']]=p['strategy']['navigation']['route']
    entry,exit_point=routes[739][:2]
    m,bundle=load_shared_motion(ROOT);b=WorldBuilder(static_maps=load_default_static_maps());obs=None;cases=[]
    for line in (folder/'director-frames.jsonl').open(encoding='utf8'):
        f=json.loads(line);w=b.build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc))
        if obs is None:
            obs=MotionObserver(m.parameters,w.map_width_km,w.map_height_km,allow_moving_start=True,dynamics=m)
            env,_=bind_island_navigation(ROOT,w,f);binding=TerrainBinding()
            manifest=json.loads((ROOT/'output/wp-reports/C1-field-cache-bindings.json').read_bytes())
            if binding.observe(ROOT,w,f,env['report'],env['public_map'],manifest)!='field':raise ValueError(binding.reason)
            descriptor=export_worker_field(ROOT/'output/map-distance-fields/packed',binding)
        s,c=obs.update(w)
        if w.sequence>739:break
        if w.sequence in routes and (w.sequence==739 or not cases or w.game_clock-cases[-1]['t']>=4):
            state=asdict(s);state.update(x=s.x-w.map_width_km/2,north=s.north-w.map_height_km/2)
            cases.append(dict(seq=w.sequence,t=w.game_clock,state=state,current=asdict(c),archived_route=routes[w.sequence]))
    packet=dict(entry=entry,exit=exit_point,bundle=bundle,descriptor=descriptor,cases=cases)
    p=subprocess.run(['node','tools/sim_channel_entry.cjs'],cwd=ROOT,input=json.dumps(packet),text=True,capture_output=True,check=True)
    r=json.loads(p.stdout)
    (ROOT/'output/wp-reports/battle16-channel-entry.json').write_text(json.dumps(r,indent=2))
    print([(q['seq'],round(q['t'],1),q['admitted_gears']) for q in r['cases']])
if __name__=='__main__':main()
