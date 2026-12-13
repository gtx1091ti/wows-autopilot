"""Reconstruct the read-only heading preview's display gates from a closed battle archive."""
import argparse
from collections import Counter
import gzip
import json
from pathlib import Path
import sys
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.battle_status import current_heading_forecast
from wows_autopilot.sandbox_replay_codec import _apply


def audit(folder,sample_path=None):
    proposals={};verdicts={};motions={}
    for event in map(json.loads,(folder/'director-training.jsonl').open(encoding='utf8')):
        if event.get('kind')=='director_strategy':
            p=event['proposal']
            proposals[p['sourceSequence'],p['issuedAt']]=p
        v=(event.get('navigation') or {}).get('latest_execution_validation') or {}
        if v.get('validation_game_clock') is not None:
            verdicts[v['source_sequence'],v['validation_game_clock']]=v
            if v.get('observed_motion'):motions[v['observed_game_clock']]=v
    state=None;counts=Counter();frames=set()
    with gzip.open(folder/'battle-sandbox.jsonl.gz','rt',encoding='utf8') as stream:
        for line in stream:
            state=_apply(state,json.loads(line))
            counts['display_snapshots']+=1
            source=state.get('decision_source') or {}
            p=proposals.get((source.get('sourceSequence'),source.get('issuedAt')))
            branch=next(iter(state['sandbox'].get('predicted_paths',[])),{})
            v=verdicts.get((branch.get('source_frame'),branch.get('validation_game_clock')))
            if not p or not v:continue
            counts['joined_snapshots']+=1
            initial=motions.get(p['issuedAt'])
            m=initial.get('observed_motion') if initial else None
            if (not m or m.get('obstructed') or p['tactical'].get('releaseRudder') is not None or
                not (p['execution'].get('intentFeedback') or {}).get('feasible') or
                (p['diagnostics'].get('director') or {}).get('unresolvedTorpedoes',0)>0):continue
            p['diagnostics']['headingForecast']={'sourceSequence':p['sourceSequence'],'issuedAt':p['issuedAt']}
            session,serial=source['battleId'].rsplit('/',1)
            world=SimpleNamespace(sequence=state['source_frame'],game_clock=state['game_clock'],source_session=session,
                battle_serial=int(serial),ships=[SimpleNamespace(own=True,alive=(state.get('own_hp') or 0)>0)])
            if current_heading_forecast(p,world,{'navigation':{'latest_execution_validation':v}}):
                counts['eligible_snapshots']+=1
                frames.add(world.sequence)
                if sample_path and abs(m['speed_knots'])>=25 and p['sourceSequence']==world.sequence:
                    sample_path.write_text(json.dumps(dict(state=state,proposal=p,motion=m,applied=initial['observed_controls'])),encoding='utf8')
                    sample_path=None
                if not p['integrationVetoes']:counts['eligible_under_previous_gate']+=1
    counts['eligible_unique_frames']=len(frames)
    return dict(capture=folder.name,counts=counts,scope='Historical gate reconstruction on matched observations; no game input or rendered-image measurement.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path);parser.add_argument('output',type=Path)
    args=parser.parse_args();result=audit(args.folder)
    args.output.write_text(json.dumps(result,indent=2),encoding='utf8')
    print(result['counts'])
