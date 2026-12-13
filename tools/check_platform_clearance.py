"""Compare nominal and two-curve execution checks on identical archived frames."""
from collections import Counter
from datetime import datetime,timezone
import importlib.util
import json
import subprocess

from check_platform_branch import ROOT,DRAFT,module,load_shared_motion
from wows_autopilot.control_rollout import Controls
from wows_autopilot.motion_observer import MotionObserver
from wows_autopilot.platform_fallback import select_platform_fallback,authorize_ranked_terrain_choice
from wows_autopilot.navigation_validation import validate_navigation
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.torpedo_tracking import TorpedoTracker
from wows_autopilot.world_state import WorldBuilder,component_rows


def compare(capture,js=None):
    folder=ROOT/'evidence/telemetry/trials'/capture
    archive=ROOT/'evidence/telemetry/trials/wp6-shore-20261207T050132Z'
    name='wows_autopilot/navigation_validation.py';path=archive/'source-snapshot'/name
    import hashlib
    if hashlib.sha256(path.read_bytes()).hexdigest()!=json.loads((archive/'plan.json').read_bytes())['source_hashes'][name]:
        raise ValueError('pre-platform guard changed')
    spec=importlib.util.spec_from_file_location('wows_autopilot.pre_platform_guard',path)
    old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
    v8,_=load_shared_motion(ROOT);variant=v8
    island=(folder/'route.jsonl').exists()
    if island:
        arena=json.loads((folder/'actual-map.json').read_bytes())['public_map']
        records=folder/'probe-journal-full.jsonl';order_file=folder/'route.jsonl'
    else:
        map_file=folder/'director-public-map.json'
        if not map_file.exists():map_file=folder/'director-ocean-public-map.json'
        arena=json.loads(map_file.read_bytes());records=folder/'director-frames.jsonl';order_file=folder/'director-training.jsonl'
    desired={}
    with order_file.open(encoding='utf8') as stream:
        for line in stream:
            r=json.loads(line)
            if island and r.get('desired'):desired[r['sequence']]=Controls(**r['desired'])
            if r.get('kind')=='tactical_decision' and (r.get('navigation') or {}).get('control'):
                desired[r['source_frame']]=Controls(**r['navigation']['control'])
    width,height=arena['widthKm'],arena['heightKm'];observer=MotionObserver(v8.parameters,width,height,allow_moving_start=True,dynamics=v8)
    tracker=TorpedoTracker();builder=None;counts=Counter();changes=[];delta=0.;parity_error=0.
    with records.open(encoding='utf8') as stream:
        for line in stream:
            f=json.loads(line);seq=f['sequence']
            if builder is None:
                builder=WorldBuilder(map_dimensions=dict(build='13699633',map=arena['mapName'],width_km=width,height_km=height,
                    scenario=component_rows(f,'battleInfo')[0]['scenario'],source='caller_supplied_arena_dimensions'),static_maps=load_default_static_maps())
            w=builder.build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc));s,_=observer.update(w)
            tracks=tracker.update(w,f,width,height)
            if seq not in desired:continue
            args=(w,f,s,desired[seq],v8.parameters,arena,tracks,w.game_clock)
            ctx={}
            a=old.validate_navigation(*args,dynamics=v8);b=validate_navigation(*args,dynamics=variant,platform_context=ctx)
            alt=[branch for branch in b['trajectories'] if 'alternative_platform' in branch]
            counts['obstructed' if s.obstructed else 'free']+=1
            if not alt and a!=b:raise ValueError(f'non-platform result changed at {capture}/{seq}')
            if not a['allowed'] and b['allowed']:raise ValueError('additional safety trajectory cleared a previous veto')
            if alt:
                counts['band_frames']+=1
                if js is not None and not s.obstructed:
                    js.stdin.write(json.dumps(dict(context=ctx,control=b['reachable_controls'],select=a['allowed']!=b['allowed']))+'\n');js.stdin.flush()
                    compared=json.loads(js.stdout.readline())
                    if compared['allowed']!=b['allowed']:raise ValueError(f'JS safety mismatch: {capture}/{seq}')
                    for one,two in zip(b['trajectories'],compared['branches'],strict=True):
                        if one['mode']!=two['mode'] or {h['kind'] for h in one['hazards']}!=set(two['hazards']):
                            raise ValueError(f'JS hazard mismatch: {capture}/{seq}/{one["mode"]}')
                        for py,other in [('map_clearance_km','map'),('ship_clearance_km','ship'),('torpedo_clearance_km','torpedo')]:
                            v=one['metrics'][py];j=two[other]
                            if (v is None)!=(j is None):raise ValueError('JS clearance missing')
                            if v is not None:parity_error=max(parity_error,abs(v-j))
                    counts['js_parity_frames']+=1
                nominal={u['mode']:u for u in a['trajectories']}
                for u in alt:
                    prior=nominal[u['mode'].removesuffix('_platform')]
                    delta=max(delta,prior['metrics']['map_clearance_km']-u['metrics']['map_clearance_km'])
            if a['allowed']!=b['allowed']:
                def validate_control(c):
                    return validate_navigation(w,f,s,c,v8.parameters,arena,tracks,w.game_clock,dynamics=variant)
                selected,proof,rank=select_platform_fallback(Controls(w.telegraph,w.rudder_command),desired[seq],a,validate_control)
                if js is not None:
                    choice=compared['selection']
                    if choice['state']!=rank['state'] or choice['selected']!=proof['desired_controls']:
                        raise ValueError(f'JS and Python selected different controls at {capture}/{seq}')
                    if not authorize_ranked_terrain_choice(proof,dict(choice,sourceSequence=seq))['allowed']:
                        raise ValueError(f'final Python check did not authorize selected control at {capture}/{seq}')
                changes.append(dict(sequence=seq,game_clock=w.game_clock,applied=[w.telegraph,w.rudder_command],
                    desired=[desired[seq].telegraph,desired[seq].rudder],before=a['allowed'],after=b['allowed'],
                    why=b['hazards'],branches=[dict(mode=u['mode'],minimum=u['metrics']['map_clearance_km'],metrics=u['metrics'],
                         platform=u.get('alternative_platform')) for u in b['trajectories']],
                    selected=[selected.telegraph,selected.rudder] if selected else None,selection=rank,
                    selected_key=proof['proposed_key'] if proof else None,
                    selected_branches=[dict(mode=u['mode'],metrics=u['metrics'],hazards=u['hazards']) for u in proof['trajectories']] if proof else []))
    if parity_error>1e-9:raise ValueError(f'clearance differs by {parity_error} km')
    return dict(capture=capture,counts=counts,changed=changes,largest_extra_clearance_loss_km=delta,max_js_clearance_difference_km=parity_error)


if __name__=='__main__':
    sources=json.loads((ROOT/'output/wp-plans/WP2/plan.json').read_bytes())['replay_captures']
    sources+=['island-terrain-trial-20261207T010134Z','director-training-20261206T235456Z']
    results=[]
    script="""const path=require('path'),rl=require('readline').createInterface({input:process.stdin});
    const dir=path.resolve('wows_autopilot');
    const cfg=require(path.resolve('output/wp-plans/WP2/motion-bundle.json'));
    const solver=require(path.join(dir,'shared_motion.js')).createDynamics(cfg);
    const {steeringSafety,selectPlatformControl}=require(path.join(dir,'platform_safety.js'));
    rl.on('line',s=>{const r=JSON.parse(s),v=steeringSafety(solver,r.context,r.control);
      if(r.select)v.selection=selectPlatformControl(solver,r.context,r.control);
      console.log(JSON.stringify(v));});"""
    with subprocess.Popen(['node','-e',script],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,cwd=ROOT) as js:
        try:
            for c in sources:
                r=compare(c,js);results.append(r);print(c,r['counts'],len(r['changed']),flush=True)
        finally:js.stdin.close()
    (ROOT/'output/wp-reports/WP6-platform-guard-offline.json').write_text(json.dumps(results,indent=2))
