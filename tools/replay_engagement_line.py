"""Replay observed helm frames and the original planner submission cadence without game input."""
import argparse
import json
from math import hypot
from datetime import datetime,timedelta,timezone
from pathlib import Path
import sys
from time import perf_counter
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.combat_loop import CombatLoop
from wows_autopilot.director_training_bridge import DirectorTrainingBridge
from wows_autopilot.main_factory import load_main_pipeline
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.world_state import WorldBuilder


def replay(folder, *, timed=False,end_frame=None):
    def read(name):return json.loads((folder/name).read_text(encoding='utf8'))
    plan=read('asymmetric-bound-plan.json');public=plan['public_map'];scenario=plan['battle_binding']['scenario']
    with (folder/'director-training.jsonl').open(encoding='utf8') as stream:
        submitted=set();confirmed=[]
        for line in stream:
            event=json.loads(line)
            if event['kind'] in ('tactical_decision','tactical_result_expired'):submitted.add(event['source_frame'])
            if event['kind']=='shot_outcome' and event.get('reload_transition_verified') and event.get('input_inserted'):
                stamps=[g['first_reload_game_clock'] for g in event.get('gun_reload_feedback',{}).values() if g.get('reload_transition_verified')]
                if stamps:confirmed.append((min(stamps),{'target':str(event['target_id']),'at':event['input_game_clock']}))
    arena={'build':plan['build'],'map':public['mapName'],'scenario':scenario,'width_km':public['widthKm'],'height_km':public['heightKm']}
    profile=json.loads((ROOT/'output/live-motion-profile.json').read_text())
    weapons,actor,_=load_main_pipeline(ROOT,max_shots=0)
    provider=DirectorTrainingBridge(ROOT,public,interval=1.,use_live_weapon_ranges=True)
    try:
        width,height=public['widthKm'],public['heightKm']
        def blocked(x,n):
            return not .5<x<width-.5 or not .5<n<height-.5 or any(
                hypot(x-width/2-c['x'],n-height/2-c['n'])<c['radiusKm']+.4 for c in public['obstacles'])
        controller=CombatLoop(profile,arena,ROOT/'assets/parameters/13699633',SimpleNamespace(width=1920,height=1080),
            blocked,weapon_coordinator=weapons,main_executor=actor,decision_provider=provider,use_live_weapon_ranges=True)
        builder=WorldBuilder(map_dimensions=dict(arena,source='original bound map'),static_maps=load_default_static_maps());rows=[];samples=0;last_clock=None;max_gap=0.
        def submit(frame,utc,sample,dispatch=None):
            nonlocal last_clock,max_gap
            clock=frame['game_clock'];max_gap=max(max_gap,clock-last_clock if last_clock is not None else 0.);last_clock=clock
            feedback=next((shot for stamp,shot in reversed(confirmed) if stamp<=clock),None)
            started=perf_counter()
            dispatch=clock if dispatch is None else dispatch
            d=controller.prepare(frame,dispatch,utc+timedelta(seconds=dispatch-clock),planning_only=True,motion_sample=sample,execution_feedback=feedback);q=d['foundation']['proposal'];line=q['strategy']['engagementLine']
            duration=perf_counter()-started
            main_order=next(o for o in d['weapon_preparation']['orders'] if o['weapon']=='main')
            main=q['execution']['fireTarget'];mark=next(o for o in d['weapon_preparation']['orders'] if o['weapon']=='secondary')
            assert main is None or (main==line['principalTargetId'] and main in line['allowedTargetIds']);assert mark['action']!='priority_lock' or str(mark['target_id']) in line['allowedTargetIds']
            rows.append(dict(frame=frame['sequence'],clock=clock,compute_ms=round(duration*1000,1),alternatives=q['diagnostics']['alternatives'],flow=line.get('flow'),search_mode=line.get('searchMode'),line=line['label'],phase=line['phase'],task=line['task'],goal=line['goal'],account=line['account'],strength=line.get('strength'),progress=line['progress'],anchor=line['anchor'],approach=line['approach'],
                local=line['localIds'],strategic_target=line['principalTargetId'],allowed=line['allowedTargetIds'],exception=line.get('exception'),transfer=line['transfer'],
                main=main,mark=mark['target_id'],gear=q['tactical']['gear'],side=q['tactical']['side'],
                heading=q['tactical'].get('heading'),waypoint=q['strategy'].get('navigation',{}).get('waypoint'),
                engagement_subject=line.get('engagementSubject'),target_yields=line.get('estimatedTargetYields',[]),
                navigation_mode=q['strategy']['mode'],hold_reason=q['diagnostics'].get('mainHoldReason'),
                visible=sum(s.alive and s.team_id!=frame['own_ship']['teamId'] for s in d['world'].ships)))
            if timed:
                finished=dispatch+duration+.01
                lease_end=min(clock+1.5,q['expiresAt'],q['issuedAt']+1.5)
                rows[-1].update(dispatch=dispatch,finished=finished,lease_end=lease_end,
                    timely=finished<=lease_end,main_order_end=min(lease_end,main_order['expires_at']))
                return finished
        latest=None;available_at=0.;last_living=None;terminal_frame=None
        with (folder/'director-frames.jsonl').open(encoding='utf8') as stream:
            for raw in stream:
                frame=json.loads(raw);utc=datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
                if end_frame is not None and frame['sequence']>end_frame:break
                world=builder.build(frame,utc);samples+=1
                own=next((s for s in world.ships if s.own),None)
                if own is not None and (own.alive is False or own.hp==0):
                    terminal_frame=world.sequence
                    break
                sample=controller.motion.sample(world)
                last_living=(frame,utc,sample)
                if timed:
                    arrival=frame['game_clock']+.1
                    if latest is not None and available_at<arrival:
                        available_at=submit(*latest,dispatch=available_at);latest=None
                    latest=(frame,utc,sample)
                    if available_at<=arrival:
                        available_at=submit(*latest,dispatch=arrival);latest=None
                elif frame['sequence'] in submitted or samples==1:
                    submit(frame,utc,sample)
        if timed and latest is not None:submit(*latest,dispatch=available_at)
        if not timed and last_living is not None and rows[-1]['frame']!=last_living[0]['sequence']:submit(*last_living)
    finally:provider.close()
    return {'capture':folder.name,'source_frames':samples,'terminal_frame':terminal_frame,'max_tactical_step_seconds':max_gap,'game_inputs':0,'schedule':'single_worker_timed' if timed else 'original_submissions',
        'assumed_frame_age_s':.1 if timed else None,'assumed_poll_overhead_s':.01 if timed else None,'decisions':rows}

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('capture',type=Path);parser.add_argument('--timed',action='store_true',help='measure planner time and feed the latest available frame to one virtual worker');parser.add_argument('--end-frame',type=int);args=parser.parse_args()
    result=replay(args.capture,timed=args.timed,end_frame=args.end_frame);out=ROOT/'output'/('engagement-line-'+args.capture.name+('-timed' if args.timed else '')+('-through-'+str(args.end_frame) if args.end_frame is not None else '')+'.json');out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({k:v for k,v in result.items() if k!='decisions'}|{'decisions':len(result['decisions']),'fire_targets':sorted({v['main'] for v in result['decisions'] if v['main']})}))
