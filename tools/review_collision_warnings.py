"""Per-battle warning episodes with independently labelled contacts or close passes."""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.collision_state import collision_danger_snapshot,warning_level


def summarize(folder,labels):
    episodes=[];current=None;coverage=Counter()
    with (folder/'probe-journal-full.jsonl').open(encoding='utf8') as stream:
        for line in stream:
            f=json.loads(line)
            if f['probe_sampling']['capture_limits']['id']!=folder.name:raise ValueError('unexpected capture')
            obs=collision_danger_snapshot(f);level=warning_level(obs);coverage[obs['state']]+=1
            if current and (not level or f['game_clock']-current['last_clock']>1.5):
                current['end_reason']='published_empty' if level==0 else 'coverage_gap'
                current=None
            if not level:continue
            if current is None:
                current=dict(first_sequence=f['sequence'],first_by_level={},end_reason='end_of_archive',last_clock=f['game_clock'])
                episodes.append(current)
            current['last_clock']=f['game_clock'];current['last_sequence']=f['sequence']
            current['first_by_level'].setdefault(level,dict(sequence=f['sequence'],clock=f['game_clock']))
    for episode in episodes:
        # Attach independent outcomes to the episode containing the labelled
        # event. Never classify an unlabelled disappearance as a near miss.
        matches=[e for e in labels if episode['first_sequence']<=e['sequence']<=episode['last_sequence']]
        episode['outcomes']=[dict(e,lead_s={k:e['game_clock']-s['clock'] for k,s in episode['first_by_level'].items()
                                            if s['clock']<=e['game_clock']}) for e in matches]
        episode['outcome_status']='labelled' if matches else 'unknown'
    return dict(capture=folder.name,coverage=coverage,episodes=episodes)


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('folder',type=Path);ap.add_argument('--labels',type=Path)
    ap.add_argument('--output',type=Path,required=True);args=ap.parse_args()
    labels=json.loads(args.labels.read_bytes()) if args.labels else []
    if any(e.get('capture')!=args.folder.name or e.get('kind') not in ('contact','close_pass')
           or not e.get('basis') for e in labels):raise ValueError('independent capture-bound labels required')
    args.output.write_text(json.dumps(summarize(args.folder,labels),indent=2))
