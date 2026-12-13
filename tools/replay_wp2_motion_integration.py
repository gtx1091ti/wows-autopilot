"""Matched archived-frame replay of formal decision/validation paths; no inputs."""
import argparse,json,sys,time,hashlib,statistics,math,traceback
from collections import Counter
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace as NS
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.combat_loop import CombatLoop
from wows_autopilot.control_rollout import Controls,rollout
from wows_autopilot.director_training_bridge import DirectorTrainingBridge
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.navigation_validation import validate_navigation
from wows_autopilot.world_state import component_rows


def navigation_source(decision):
    if decision['navigation']['state'] == 'offline_foundation_proposal':
        assert decision['foundation']['suggested_controls'] == decision['navigation']['control']
        return 'JS suggested_controls'
    return decision['navigation'].get('tactical_mode', decision['navigation']['state'])


def run(capture,destination,limit=None,*,shared_baseline=False,gear_cap=False):
    if (destination/(capture+'.json')).exists():raise ValueError('replay output already exists; use a new output directory')
    folder=ROOT/'evidence/telemetry/trials'/capture;source=folder/'director-frames.jsonl'
    payload=source.read_bytes();frames=[json.loads(l) for l in payload.splitlines() if l]
    available=len(frames)
    if limit:frames=frames[:limit]
    map_file=folder/'director-public-map.json'
    if not map_file.exists():map_file=folder/'director-ocean-public-map.json'
    map_data=json.loads(map_file.read_text(encoding='utf8'))
    profile=json.loads((ROOT/'output/live-motion-profile.json').read_text(encoding='utf8'))
    schema=json.loads((ROOT/'assets/ui/13699633/weapon-ui-schema.json').read_text(encoding='utf8'))
    shared,bundle=load_shared_motion(ROOT,profile);info=component_rows(frames[0],'battleInfo')[0]
    arena={'build':'13699633','map':map_data['mapName'],'scenario':info['scenario'],'width_km':map_data['widthKm'],'height_km':map_data['heightKm']}
    controllers={};providers={};failures={};rows=[];latencies={'before':[],'after':[]};began=time.perf_counter()
    def blocked(x,n):
        return (not .5<x<map_data['widthKm']-.5 or not .5<n<map_data['heightKm']-.5 or
                any(math.hypot(x-map_data['widthKm']/2-c['x'],n-map_data['heightKm']/2-c['n'])<c['radiusKm']+.4 for c in map_data.get('obstacles',[])))
    for mode in ('before','after'):
        model=shared if shared_baseline or mode=='after' else None
        comparison_bundle=bundle
        if gear_cap and mode=='after':
            from wows_autopilot.motion_dynamics import ShipMotionModel
            k=dict(bundle['kinematics'],turn_drag_gear_cap=True)
            model=ShipMotionModel(shared.parameters,k);model.identity=dict(shared.identity,experimental='WP6-T')
            comparison_bundle=dict(bundle,kinematics=k,identity=model.identity)
        provider=DirectorTrainingBridge(ROOT,map_data,interval=1.,use_live_weapon_ranges=True,motion_bundle=comparison_bundle if model else None)
        providers[mode]=provider
        controllers[mode]=CombatLoop(profile,arena,ROOT/'assets/parameters/13699633',NS(width=1920,height=1080),blocked,
            verify_loadout=False,weapon_coordinator=NS(ui_schema=schema),decision_provider=provider,
            allowed_auxiliary_kinds=set(),use_live_weapon_ranges=True,motion_model=model)
    try:
        for index,frame in enumerate(frames):
            row={'sequence':frame['sequence'],'game_clock':frame['game_clock']};stamp=datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
            for mode,controller in controllers.items():
                if mode in failures:row[mode]={'state':'not_processed_after_failure'};continue
                started=time.perf_counter()
                try:
                    decision=controller.prepare(frame,frame['game_clock'],stamp,planning_only=True)
                    if decision['state']=='dead':row[mode]={'state':'observed_dead'};continue
                    current=decision['current'];state=decision['motion'];desired=Controls(**decision['navigation']['control'])
                    model=controller.dynamics;guard=validate_navigation(decision['world'],frame,state,desired,controller.params,map_data,decision['torpedoes'],frame['game_clock'],dynamics=model)
                    trace=rollout(state,[(current,30.)],controller.params,dt=.5,initial_controls=current,
                                  step_function=model.advance if model else None)
                    proposal=decision['foundation']['proposal'];nav=proposal['strategy'].get('navigation') or {}
                    row[mode]={'state':'decision','control':{'telegraph':desired.telegraph,'rudder':desired.rudder},
                        'target':decision['focus_id'],'strategy':proposal['strategy'].get('goal'),'side':proposal['tactical'].get('side'),
                        'decision_reason':proposal['diagnostics'].get('decisionReason'),'route_reachable':nav.get('routeReachable'),
                        'validation_allowed':guard['allowed'],'validation_hazards':[h['kind'] for h in guard['hazards']],
                        'endpoint_30s_common_control':[trace[-1][1].x,trace[-1][1].north],
                        'shared_guard':guard.get('shared_motion_model'),'director_motion':proposal['diagnostics']['director'].get('motionModel'),
                        'runtime_milliseconds':(time.perf_counter()-started)*1000}
                    end = trace[-1][1]
                    hazard_ids = {tuple(h['id']) for h in guard['hazards'] if h['kind'] == 'observed_torpedo_path'}
                    row[mode].update(
                        control_source=navigation_source(decision),
                        observed_controls=guard['observed_controls'],
                        observed_xy=[state.x, state.north],
                        speed_knots=state.speed_knots,
                        endpoint_heading_deg=end.heading_deg,
                        endpoint_speed_knots=end.speed_knots,
                        guard_branches=[{'mode': b['mode'], 'metrics': b['metrics'], 'hazards': b['hazards']}
                                        for b in guard['trajectories']],
                        tracked_torpedoes=[t for t in decision['torpedoes'] if tuple(t['id']) in hazard_ids])
                    latencies[mode].append(row[mode]['runtime_milliseconds'])
                except Exception as error:
                    failures[mode]={'sequence':frame['sequence'],'type':type(error).__name__,'error':str(error),'traceback':traceback.format_exc()}
                    row[mode]={'state':'failed',**failures[mode]}
            if all(row.get(m,{}).get('state')=='decision' for m in ('before','after')):
                a,b=row['before'],row['after'];row['control_changed']=a['control']!=b['control']
                row['endpoint_delta_m']=((a['endpoint_30s_common_control'][0]-b['endpoint_30s_common_control'][0])**2+
                                         (a['endpoint_30s_common_control'][1]-b['endpoint_30s_common_control'][1])**2)**.5*1000
            rows.append(row)
            if index%100==0:print(json.dumps({'capture':capture,'processed':index+1,'total':len(frames),'failed_modes':list(failures)}),flush=True)
            if len(failures)==2:break
    finally:
        for provider in providers.values():provider.close()
    matched=[r for r in rows if 'control_changed' in r];deltas=sorted(r['endpoint_delta_m'] for r in matched)
    changes=Counter(str(r['before']['control'])+' -> '+str(r['after']['control']) for r in matched if r['control_changed'])
    new_guards=[r for r in matched if r['before']['validation_allowed'] and not r['after']['validation_allowed']]
    new_unreachable=[r['sequence'] for r in matched if r['before']['route_reachable'] is not False and r['after']['route_reachable'] is False]
    no_feasible={m:sum('feasible' in f['error'].lower() or 'empty control domain' in f['error'].lower() for k,f in failures.items() if k==m) for m in controllers}
    summary={'capture_id':capture,'source_sha256':hashlib.sha256(payload).hexdigest(),'available_frames':available,'selected_frames':len(frames),
        'processed_frames':len(rows),'matched_decision_frames':len(matched),'controls_changed':sum(r['control_changed'] for r in matched),
        'control_transition_counts':dict(changes),'endpoint_delta_m':{'median':statistics.median(deltas) if deltas else None,'max':max(deltas) if deltas else None},
        'new_execution_guard_rejections':len(new_guards),'new_guard_hazards':dict(Counter(h for r in new_guards for h in r['after']['validation_hazards'])),
        'new_route_unreachable_frames':new_unreachable,'explicit_no_feasible_errors':no_feasible,'failures':failures,
        'latency_ms':{m:{'median':statistics.median(v) if v else None,'max':max(v) if v else None} for m,v in latencies.items()},
        'wall_seconds':time.perf_counter()-began,'native_inputs':0,'native_backend_constructed':False,'future_motion_observations_used':False,
        'scope':'Same recorded frames, separate causal states. Common-control endpoint delta isolates model changes; recorded future poses do not acknowledge hypothetical controls. Actor-specific shot execution feedback is not synthesized.',
        'no_feasible_semantics':'Explicit planner errors, route reachability, and execution-guard rejections are reported separately; a rejected selected trajectory does not prove that every candidate was infeasible.'}
    destination.mkdir(parents=True,exist_ok=True)
    (destination/(capture+'.json')).write_text(json.dumps({**summary,'rows':rows},ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(summary,ensure_ascii=False),flush=True);return summary


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--limit',type=int);ap.add_argument('--capture');ap.add_argument('--output',type=Path,default=ROOT/'output/wp-reports/WP2-replay');args=ap.parse_args()
    plan=json.loads((ROOT/'output/wp-plans/WP2/plan.json').read_text(encoding='utf8'));captures=[args.capture] if args.capture else plan['replay_captures']
    if any(c not in plan['replay_captures'] for c in captures):raise ValueError('capture not in frozen WP2 plan')
    reports=[run(c,args.output,args.limit) for c in captures]
    (args.output/'summary.json').write_text(json.dumps(reports,ensure_ascii=False,indent=2),encoding='utf8')


if __name__=='__main__':main()
