"""Build fixed, observable inputs for the director from a completed game.
No client window, UI controls, future orders or new output damage are used.
"""
from pathlib import Path
from datetime import datetime,timezone
from dataclasses import replace
import argparse,json,sys,gzip
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.motion_observer import MotionObserver
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.director_training_bridge import DirectorTrainingBridge,FoundationWorker
from wows_autopilot.static_map_dimensions import load_default_static_maps


class InputCaptured(Exception):pass


def export(folder,destination,first,last):
    read=lambda name:json.loads((folder/name).read_bytes())
    plan=read('director-plan.json');arena=read('director-public-map.json')
    capture=plan['capture_id']
    if folder.name!=capture:raise ValueError('wrong capture')
    w,h=arena['widthKm'],arena['heightKm']
    identity=read('director-training-summary.json')['motion_model_identity']
    model,bundle=load_shared_motion(ROOT,candidate_path=identity['candidate_path'])
    if identity!=bundle['identity']:raise ValueError('configuration mismatch')
    provider=DirectorTrainingBridge(ROOT,arena,interval=.5,use_live_weapon_ranges=True,
        motion_bundle=bundle,offline_terrain_report=plan['public_map_report'])
    provider.independent_helm=True
    builder=WorldBuilder(static_maps=load_default_static_maps())
    observer=MotionObserver(model.parameters,w,h,allow_moving_start=True,dynamics=model)
    saved={};proof=None;shots=[]
    for raw in (folder/'director-training.jsonl').open('rb'):
        if b'"director_strategy"' in raw[:80]:
            q=json.loads(raw)['proposal']
            saved[q['sourceSequence']]=dict(tactical=q['tactical'],battleId=q['battleId'],at=q['issuedAt'])
        elif b'"map_projection_calibration_verified"' in raw[:90]:proof=json.loads(raw)['calibration']
        elif b'"shot_input"' in raw[:70]:
            r=json.loads(raw)
            if r.get('input_inserted'):shots.append(dict(target=str(r['target_id']),at=r['input_game_clock']))
    captured=[]
    def intercept(worker,packet):
        if packet['sequence']>=first:
            captured.append(packet)
        raise InputCaptured()
    committed=None;count=0;bound=False
    try:
        with patch.object(FoundationWorker,'request',intercept):
            for line in (folder/'director-frames.jsonl').open('rb'):
                frame=json.loads(line);seq=frame['sequence'];clock=frame['game_clock']
                if seq>last:break
                if not bound and proof and seq>proof['world_source_frame'] and builder.context:
                    builder.accept_map_projection_calibration(proof)
                    bound=True
                world=builder.build(frame,datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc))
                if not frame['own_ship']['alive']:break
                if world.map_width_km is None:continue
                world=replace(world,map_width_km=w,map_height_km=h)
                state,controls=observer.update(world)
                if seq>=first-12 or count==0:
                    provider.commitment=committed
                    provider.observe_execution(next((s for s in reversed(shots) if s['at']<clock),None))
                    try:provider.observe(world,frame,state,controls,{},(w/2,h/2),None)
                    except InputCaptured:count+=1
                    else:raise RuntimeError('unexpected live request path')
                if seq in saved:
                    q=saved[seq]
                    committed=dict(q['tactical'],battleId=q['battleId'])
    finally:provider.close()
    if not captured:raise ValueError('no accepted source frames')
    destination.parent.mkdir(parents=True,exist_ok=True)
    with gzip.open(destination,'wt',encoding='utf8') as fp:
        for packet in captured:
            json.dump(packet,fp,separators=(',',':'),allow_nan=False);fp.write('\n')
    print(capture,len(captured),captured[0]['sequence'],captured[-1]['sequence'],
          sorted({p['navigationTerrain']['source'] for p in captured}))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('folder',type=Path);p.add_argument('output',type=Path)
    p.add_argument('--first',type=int,required=True);p.add_argument('--last',type=int,required=True)
    a=p.parse_args();export(a.folder,a.output,a.first,a.last)

