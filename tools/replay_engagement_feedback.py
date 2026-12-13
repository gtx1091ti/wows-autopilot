"""Compare the new target and posture decisions on the archived observed ship states."""
from pathlib import Path
from datetime import datetime,timezone
from types import SimpleNamespace
from collections import Counter
import argparse,json,math,sys,time
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.combat_loop import CombatLoop
from wows_autopilot.director_training_bridge import DirectorTrainingBridge
from wows_autopilot.motion_runtime import load_shared_motion

def replay(folder,start,end,*,without_last_seen_tracks=False):
    arena=json.loads((folder/'director-public-map.json').read_bytes())
    identity=json.loads((folder/'director-training-summary.json').read_bytes())['motion_model_identity']
    m,bundle=load_shared_motion(folder/'source-snapshot',candidate_path=identity['candidate_path'])
    if bundle['identity']['candidate_sha256']!=identity['candidate_sha256']:raise ValueError('archived model identity mismatch')
    profile=json.loads((ROOT/'output/live-motion-profile.json').read_bytes())
    plan=json.loads((folder/'director-plan.json').read_bytes())
    report=json.loads((folder/'public-map-evidence.json').read_bytes());binding=plan['battle_binding']
    old={};shot_events=[]
    for line in (folder/'director-training.jsonl').open(encoding='utf8'):
        event=json.loads(line);kind=event.get('kind')
        if kind=='director_strategy':old[event['observed_sequence']]=event['proposal']
        if kind=='shot_outcome' and event.get('reload_transition_verified'):
            shot_events.append((event.get('feedback_observed_game_clock') or event['input_game_clock'],
                                dict(target=str(event['target_id']),at=event['input_game_clock'])))
    provider=DirectorTrainingBridge(ROOT,arena,interval=1,use_live_weapon_ranges=True,motion_bundle=bundle,offline_terrain_report=report)
    if without_last_seen_tracks:
        send=provider.worker.request
        def old_observations(packet):
            for enemy in packet['visibleEnemies']:
                enemy['motionEstimate'].pop('eastKmPerSecond',None)
                enemy['motionEstimate'].pop('northKmPerSecond',None)
            return send(packet)
        provider.worker.request=old_observations
    ui=json.loads((ROOT/'assets/ui/13699633/weapon-ui-schema.json').read_bytes())
    loop=CombatLoop(profile,dict(build='13699633',map=arena['mapName'],scenario=binding['scenario'],width_km=arena['widthKm'],height_km=arena['heightKm']),
        ROOT/'assets/parameters/13699633',SimpleNamespace(width=1920,height=1080),lambda x,n:False,verify_loadout=False,
        weapon_coordinator=SimpleNamespace(ui_schema=ui),decision_provider=provider,allowed_auxiliary_kinds=set(),
        use_live_weapon_ranges=True,motion_model=m,independent_controls=True)
    out=[]
    try:
        for line in (folder/'director-frames.jsonl').open(encoding='utf8'):
            f=json.loads(line);t=f['game_clock']
            if t>end:break
            feedback=next((v for stamp,v in reversed(shot_events) if stamp<=t),None)
            utc=datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc);began=time.perf_counter()
            p=loop.prepare(f,t,utc,planning_only=True,execution_feedback=feedback)
            if t<start or 'foundation' not in p:continue
            prop=p['foundation']['proposal'];original=old.get(f['sequence']);strategy=prop['strategy'];guard=strategy.get('navigationGuard') or {}
            out.append(dict(seq=f['sequence'],t=t,ms=1000*(time.perf_counter()-began),subject=prop['tactical'].get('target'),
                            fire=prop['execution'].get('fireTarget'),old_fire=(original or {}).get('execution',{}).get('fireTarget'),
                            hold=strategy.get('fireLaneHold'),dual_admission=strategy.get('dualBeamAdmission'),
                            selection=prop['tactical'],old_selection=(original or {}).get('tactical'),
                            last_seen_broadside=strategy.get('lastSeenBroadsideReview'),
                            guard=guard.get('reason'),dual_seconds=guard.get('projectedDualBroadsideSeconds')))
    finally:provider.close()
    return out
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('capture');p.add_argument('outfile',type=Path);p.add_argument('--start',type=float,default=340);p.add_argument('--end',type=float,default=500)
    p.add_argument('--without-last-seen-tracks',action='store_true',help='offline control group, omits the measured water-track vectors')
    a=p.parse_args();rows=replay(ROOT/'evidence/telemetry/trials'/a.capture,a.start,a.end,without_last_seen_tracks=a.without_last_seen_tracks)
    a.outfile.write_text(json.dumps(rows,separators=(',',':')),encoding='utf8')
    print(len(rows),'fire holds',sum(bool(r['hold']) for r in rows),'dual filtered',sum(bool(r['dual_admission'] and r['dual_admission']['after']<r['dual_admission']['before']) for r in rows))
