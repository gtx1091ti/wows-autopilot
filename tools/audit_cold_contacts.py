"""Separate a fresh observation track from a newly visible map contact."""
import json
from pathlib import Path
from collections import defaultdict,Counter
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"output/wp-reports"


def main():
    w=json.loads((BASE/'motion-noise-audit.json').read_bytes())['rows']
    by_capture=defaultdict(list)
    for r in w:
        if r['cold']:
            by_capture[r['capture']].append(r)
    observed=[]
    for capture,rows in by_capture.items():
        ids={r['uid'] for r in rows}
        times=defaultdict(list)
        with (ROOT/'evidence/telemetry/trials'/capture/'director-frames.jsonl').open('rb') as fp:
            for raw in fp:
                if not raw.endswith(b'\n'):continue
                frame=json.loads(raw)
                if not frame.get('battle_started'):continue
                t=frame['game_clock']
                if t>max(r['t'] for r in rows):break
                for s in frame.get('visible_ships',[]):
                    uid=s.get('uiId')
                    if uid not in ids or not s.get('alive'):continue
                    marker=frame['components']['visible_entities'].get(str(uid),{}).get('mapPosition') or {}
                    if marker.get('position'):times[uid].append(t)
        for r in rows:
            start=r['t']-r['span']
            history=[u for u in times[r['uid']] if u<=start]
            recent=[u for u in history if u>=start-3]
            if recent and start-recent[-1]<=1 and start-recent[0]>=1.5:
                state='already_visible'
            elif history:state='some_history'
            else:state='no_recorded_prior'
            later=[a for a in w if not a['cold'] and a['uid']==r['uid'] and a['capture']==r['capture']
                   and 2<=a['t']-r['t']<=4.5 and 'centre3' in a and 'centre3' in r]
            m=min(later,key=lambda a:a['t']) if later else None
            observed.append(dict(state=state,previous_map_age=start-history[-1] if history else None,early=r,later=m))
    matched=[r for r in observed if r['later']]
    summary={k:[round(float(np.median([r[when][k] for r in matched if k in r['early'] and k in r['later']])),4)
                for when in ('early','later')] for k in ('centre1','centre3','samples','v1_gap','yaw3','residual','accel_noise')}
    result=dict(counts=dict(Counter(r['state'] for r in observed)),n_pairs=len(matched),medians=summary,
                lower_error_later=sum(r['later']['centre3']<r['early']['centre3'] for r in matched))
    print(result)
    (BASE/'cold-contact-audit.json').write_text(json.dumps(dict(summary=result,pairs=observed),indent=2),encoding='utf8')


if __name__=='__main__':
    main()
