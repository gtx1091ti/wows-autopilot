"""Classify each archived ordinary-transit reverse proposal using the revised fallback gate."""
from collections import Counter
from datetime import datetime,timezone
import hashlib,json,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
STAGE=ROOT/'output/wp-plans/C1-field-transit-cost'
sys.path.insert(0,str(STAGE))
from wows_autopilot.world_state import WorldBuilder,component_rows
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.motion_observer import MotionObserver
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.navigation_validation import steering_context
from wows_autopilot.torpedo_tracking import TorpedoTracker
from wows_autopilot.island_training_binding import bind_island_navigation
from wows_autopilot.terrain_field import TerrainBinding,export_worker_field

def replay(capture):
    folder=ROOT/'evidence/telemetry/trials'/capture;logs=folder/'director-training.jsonl'
    wanted={};published=set();versions=set();repeated=0;excluded=Counter()
    with logs.open(encoding='utf8') as stream:
        for line in stream:
            v=json.loads(line)
            if v.get('kind')!='director_strategy':continue
            p=v['proposal'];seq=v['observed_sequence']
            signature=(seq,p['sourceSequence'],p['strategy'].get('phase'),
                       (p['strategy'].get('navigationGuard') or {}).get('reason'),
                       tuple(sorted(p['execution']['steeringProposal'].items())))
            if signature in versions:
                repeated+=1;continue
            versions.add(signature);published.add(seq)
            st=p['strategy'];guard=st.get('navigationGuard') or {};order=p['execution']['steeringProposal']
            if order['gear']>=0:continue
            if st.get('phase')=='transit' and guard.get('reason')=='follow_clear_public_route':
                wanted.setdefault(seq,dict(proposals=[]))['proposals'].append(dict(archived=order,issued_sequence=p['sourceSequence']))
            else:excluded[str((st.get('phase'),guard.get('reason')))]+=1
    if not wanted:
        return dict(capture=capture,source='no classification query required',strategies=len(published),
                    distinct_versions=len(versions),repeated_records=repeated,other_reverse=dict(excluded),
                    log_sha256=hashlib.sha256(logs.read_bytes()).hexdigest(),counts={},rows=[])
    builder=WorldBuilder(static_maps=load_default_static_maps());observer=None;tracks=TorpedoTracker()
    model,bundle=load_shared_motion(STAGE);binding=TerrainBinding()
    manifest=json.loads((ROOT/'output/wp-reports/C1-field-cache-bindings.json').read_bytes())
    rows=[];work=[]
    for line in (folder/'director-frames.jsonl').open(encoding='utf8'):
        f=json.loads(line);seq=f['sequence']
        if observer and (not wanted or seq>max(wanted)):break
        stamp=datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc)
        world=builder.build(f,stamp)
        if observer is None:
            env,_=bind_island_navigation(ROOT,world,f);arena=env['public_map']
            source=binding.observe(ROOT,world,f,env['report'],arena,manifest)
            desc=export_worker_field(ROOT/'output/map-distance-fields/packed',binding) if source=='field' else None
            observer=MotionObserver(model.parameters,world.map_width_km,world.map_height_km,allow_moving_start=True,dynamics=model)
        state,current=observer.update(world)
        tt=tracks.update(world,f,world.map_width_km,world.map_height_km)
        if seq not in wanted:continue
        row=dict(sequence=seq,**wanted[seq],hud_kn=world.speed_knots,fit_kn=state.speed_knots,short_kn=state.contact_velocity[0] if state.contact_velocity else None)
        speeds=(row['hud_kn'],row['short_kn'])
        if any(v is None for v in speeds):row['classification']='not_eligible_missing_speed'
        elif max(map(abs,speeds))>9:row['classification']='forbidden_speed'
        else:
            ctx=steering_context(world,f,state,model.parameters,arena,tt,world.game_clock)
            if not ctx:row['classification']='unverified_guard_context'
            else:work.append(dict(sequence=seq,ctx=ctx))
        rows.append(row)
    if work:
        js="""
        const fs=require('fs'),base=process.argv[1],a=JSON.parse(fs.readFileSync(0,'utf8'));
        const m=require(base+'/wows_autopilot/shared_motion.js').createDynamics(a.bundle);
        const check=require(base+'/wows_autopilot/platform_safety.js').steeringSafety;
        const field=a.desc?new (require(base+'/wows_autopilot/terrain_field.js').TerrainField)(a.packed,a.desc):null;
        const results=a.work.map(({sequence,ctx})=>{
          if(field)ctx.terrainField=field;
          let forward=0,reverse=0;const vetoes={};
          for(let gear=-1;gear<=4;gear++)for(let rudder=-2;rudder<=2;rudder++){
            if(ctx.jammed_axes.includes('telegraph')&&gear!==ctx.current.telegraph||ctx.jammed_axes.includes('rudder')&&rudder!==ctx.current.rudder)continue;
            const p=check(m,ctx,{telegraph:gear,rudder});
            if(p.allowed){if(gear<0)reverse++;else forward++;}
            else if(gear>=0)for(const h of new Set([...ctx.existingHazards,...p.branches.flatMap(b=>b.hazards)]))vetoes[h]=(vetoes[h]||0)+1;
          }
          return {sequence,forward,reverse,vetoes,classification:forward?'forbidden_forward_or_neutral_available':reverse?'fallback_entry_eligible':'no_approved_reverse'};
        });console.log(JSON.stringify(results));
        """
        proc=subprocess.run(['node','-e',js,str(STAGE)],input=json.dumps(dict(bundle=bundle,desc=desc,work=work,packed=str(ROOT/'output/map-distance-fields/packed'))),text=True,capture_output=True,check=True)
        checks={v['sequence']:v for v in json.loads(proc.stdout)}
        for row in rows:row.update(checks.get(row['sequence'],{}))
    if {r['sequence'] for r in rows}!=set(wanted):raise ValueError('incomplete recorded observation match')
    return dict(capture=capture,source=source,binding_reason=binding.reason,strategies=len(published),distinct_versions=len(versions),repeated_records=repeated,other_reverse=dict(excluded),
                log_sha256=hashlib.sha256(logs.read_bytes()).hexdigest(),counts=dict(Counter(r['classification'] for r in rows)),rows=rows)

if __name__=='__main__':
    captures=json.loads((ROOT/'output/wp-plans/WP2/plan.json').read_bytes())['replay_captures']+['asymmetric-battle-20261206T105101126977Z']
    results=[replay(c) for c in captures]
    (ROOT/'output/wp-reports/C1-four-archive-reverse-classification.json').write_text(json.dumps(results,indent=2))
    for r in results:print(r['capture'],r['strategies'],r['source'],r['counts'])
