"""Compare Python and JS hull sweeps over the available recorded asymmetric validation paths."""
from collections import Counter
from datetime import datetime,timezone
import hashlib,json,subprocess,sys,time
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.island_training_binding import bind_island_navigation
from wows_autopilot.terrain_field import TerrainBinding,capsule_clearance,export_worker_field
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.static_map_dimensions import load_default_static_maps

def check(folder):
    with (folder/'director-frames.jsonl').open(encoding='utf8') as fp:f=json.loads(next(fp))
    world=WorldBuilder(static_maps=load_default_static_maps()).build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc))
    env,_=bind_island_navigation(ROOT,world,f);arena=env['public_map']
    b=TerrainBinding();manifest=json.loads((ROOT/'output/wp-reports/C1-field-cache-bindings.json').read_bytes())
    source=b.observe(ROOT,world,f,env['report'],arena,manifest)
    if source!='field':return dict(capture=folder.name,source=source,reason=b.reason)
    cache=ROOT/'output/map-distance-fields/packed';d=export_worker_field(cache,b)
    js="""
    const {TerrainField}=require('./wows_autopilot/terrain_field.js');
    const f=new TerrainField(process.argv[1],JSON.parse(process.argv[2]));
    require('readline').createInterface({input:process.stdin}).on('line',s=>console.log(JSON.stringify(JSON.parse(s).map(p=>Math.min(...f.capsule(p))))));
    """
    counts=Counter();ms=[];diff=[];gapmax=0;seen=set()
    with subprocess.Popen(['node','-e',js,str(cache),json.dumps(d)],cwd=ROOT,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True) as worker:
        try:
            with (folder/'director-training.jsonl').open(encoding='utf8') as fp:
                for line in fp:
                    r=json.loads(line);v=(r.get('navigation') or {}).get('latest_execution_validation') or {}
                    branches=v.get('trajectories') or []
                    seq=v.get('source_sequence')
                    if not branches or seq in seen:continue
                    seen.add(seq);t=time.perf_counter()
                    poses=[np.array([(p['x']-world.map_width_km/2,p['north']-world.map_height_km/2,p['heading_degrees']) for p in branch['points']]) for branch in branches]
                    mins=[float(capsule_clearance(b.field,s).min()) for s in poses];ms.append((time.perf_counter()-t)*1000)
                    worker.stdin.write(json.dumps([s.tolist() for s in poses])+'\n');worker.stdin.flush()
                    values=json.loads(worker.stdout.readline());gapmax=max(gapmax,max(abs(x-y) for x,y in zip(mins,values,strict=True)))
                    old=not any(h['kind']=='public_obstacle' for h in v.get('hazards',[]));new=min(mins)>=.300
                    counts[f'proxy_{old}_field_{new}']+=1
                    if old!=new:diff.append(dict(sequence=seq,old_terrain_allowed=old,new_terrain_allowed=new,field_min_km=min(mins)))
        finally:worker.stdin.close()
    return dict(capture=folder.name,source=source,field_id=b.field_id,frames=len(ms),p99_ms=float(np.percentile(ms,99)) if ms else None,
                max_abs_js_python_km=gapmax,counts=counts,differences=diff,
                scope='Recorded proposed trajectories only. Independent field terrain veto; this is not full policy replay.')
if __name__=='__main__':
    p=ROOT/'output/wp-reports';sources=json.loads((ROOT/'output/wp-plans/WP2/plan.json').read_bytes())['replay_captures']+['asymmetric-battle-20261206T105101126977Z']
    results=[]
    for c in sources:
        try:r=check(ROOT/'evidence/telemetry/trials'/c)
        except ValueError as e:r=dict(capture=c,source='unbound',reason=str(e))
        results.append(r);print({k:r.get(k) for k in ('capture','source','frames','p99_ms','max_abs_js_python_km')},flush=True)
    (p/'C1-field-recorded-sweeps.json').write_text(json.dumps(results,indent=2))
