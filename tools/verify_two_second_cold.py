"""Score newly observed contacts, previously excluded for lacking a mature baseline."""
from bisect import bisect_left
from pathlib import Path
import argparse,json,sys
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.replay_two_second_motion import records,pose,prediction,region_anchors,load_main_models
from wows_autopilot.structured_target_motion import short_motion_fit
from tools.study_two_second_residuals import stats


def paired(folder,models):
    rows=[]
    for key,track in records(folder).items():
        times=[s['game_clock'] for s in track]
        start=0;previous=-float('inf')
        for i,r in enumerate(track):
            t=times[i];h=r['h'];model=r['model']
            if i and t-times[i-1]>1:start=i
            if not (1.75<=t-times[start]<4.5 and t-previous>=.25 and .1<=h<=15):continue
            if model['history_span_s']>=4.5 or r['pid'] not in models:continue
            j=bisect_left(times,t+h)
            if j>=len(track) or times[j]-times[j-1]>.35 or any(times[k]-times[k-1]>1 for k in range(i+1,j+1)):continue
            window=track[max(start,bisect_left(times,t-2)):i+1]
            candidate=short_motion_fit(window,model['speed_cap_km_s'])
            if not candidate:continue
            baseline=dict(candidate,projection_origin_offset_km=(0,0),net_longitudinal_acceleration_km_s2=0.,
                          acceleration_evidence={'acceleration_supported':False})
            previous=t
            f=(t-times[j-1]+h)/(times[j]-times[j-1])
            future=pose(track[j-1])*(1-f)+pose(track[j])*f
            off=region_anchors(models[r['pid']].dimensions)[r['part']][2]*.03/15
            displacement=future[:2]-pose(r)[:2]+off*np.array((np.sin(future[2]),np.cos(future[2])))
            def error(s,final):return float(1000*np.linalg.norm(prediction(s,h,off,final)-displacement))
            rows.append(dict(capture=folder.name,id=key[-1],t=t,h=h,age=t-times[start],span=candidate['history_span_s'],
                             original=error(baseline,False),corrected=error(candidate,False),final=error(candidate,True)))
    return rows


def summary(rows):
    return dict(n=len(rows),battles=len({r['capture'] for r in rows}),targets=len({(r['capture'],r['id']) for r in rows}),
                **{key:stats([r[key] for r in rows]) for key in ('original','corrected','final')}) if rows else dict(n=0)


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('--output',type=Path,required=True)
    args=ap.parse_args()
    models=load_main_models(ROOT);rows=[]
    for p in sorted((ROOT/'evidence/telemetry/trials').glob('asymmetric-battle-*/director-training.jsonl')):
        if (p.parent/'director-frames.jsonl').exists():rows.extend(paired(p.parent,models))
    results={'all':summary(rows),'vm':summary([r for r in rows if '20261212T' in r['capture']]),
             'first_two_seconds':summary([r for r in rows if r['age']<=2.]),
             'max_span_s':max((r['span'] for r in rows),default=None)}
    print(results)
    args.output.write_text(json.dumps(dict(scope='New contact observations excluded from mature comparison. Same archives, overlapping windows and shared future outcomes. Not independent battles.',
        summary=results,windows=rows),indent=2))

