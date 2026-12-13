"""Post-hoc WP2b risk and trajectory comparison. Future poses are diagnostic only."""
import json,math,statistics
from pathlib import Path
from collections import Counter
from bisect import bisect_left
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'output/wp-reports/WP2b-replay'
def ranges(rows):
    groups=[]
    for row in rows:
        n=row['sequence']
        if not groups or n!=groups[-1][-1]+1: groups.append([])
        groups[-1].append(n)
    return [[g[0],g[-1],len(g)] for g in groups]
def analyze(path):
    rows=json.loads(path.read_bytes());ms=('before','after')
    ref=json.loads((ROOT/'output/wp-reports/WP2-attribution'/path.name).read_bytes())
    observed={r['sequence']:r['after']['observed_controls'] for r in ref['rows']}
    clocks=[r['t'] for r in rows];byseq={r['sequence']:i for i,r in enumerate(rows)}
    post={}
    for m in ms:
        errors=[];held=[];seen=set()
        for row in rows:
            q=row[m];source=q['source']
            if source in seen:continue
            seen.add(source);i=byseq[source];end=clocks[i]+16;j=bisect_left(clocks,end,lo=i+1)
            if j>=len(rows) or max(clocks[k]-clocks[k-1] for k in range(i+1,j+1))>1:continue
            a,b=rows[j-1],rows[j];alpha=(end-a['t'])/(b['t']-a['t'])
            x,n=[a[k]+alpha*(b[k]-a[k]) for k in ('x','n')]
            pred=q['endPosition'];err=1000*math.hypot(x-pred['x'],n-pred['n']);errors.append(err)
            if all(observed[r['sequence']]==q['control'] for r in rows[i:j+1]):held.append(err)
        post[m]=dict(windows=len(errors),median_m=statistics.median(errors),held_windows=len(held),held_median_m=statistics.median(held) if held else None)
    def terrain(r,m):return (r[m]['guard'] or {}).get('reason')=='restore_maneuvering_clearance'
    fast=[r for r in rows if r['speed']>17]
    bad=[r for r in rows if r['after']['min']<r['before']['min']-1e-9]
    crosses=[r for r in rows if r['before']['min']>=.3>r['after']['min']]
    residual={}
    for r in fast:
        if r['after']['control']['telegraph']<0:
            kind=(r['after']['guard'] or {}).get('reason','tactical')
            residual.setdefault(kind,[]).append(r)
    checks=[r for r in rows if r['sequence'] in (241,272,306,1026,1261)] if '110517' in path.stem else []
    return dict(capture=path.stem,frames=len(rows),changed=sum(r['before']['control']!=r['after']['control'] for r in rows),
        fast_recovery_reverse={m:sum(terrain(r,m) and r[m]['control']['telegraph']<0 for r in fast) for m in ms},
        all_fast_remaining_reverse={k:ranges(v) for k,v in residual.items()},worse_minimum=ranges(bad),
        worst_decline_km=max((r['before']['min']-r['after']['min'] for r in bad),default=0),
        new_threshold_crossings=ranges(crosses),new_terrain_violation=ranges([r for r in rows if r['before']['newTerrain']==0<r['after']['newTerrain']]),
        speed_disagreement=ranges([r for r in rows if abs(r['hud']-r['speed'])>1]),speed_disagreement_recovery=ranges([r for r in rows if abs(r['hud']-r['speed'])>1 and terrain(r,'after')]),
        post_hoc_16s=post,five_examples=checks)
if __name__=='__main__':
    files=sorted(OUT.glob('asymmetric*.json'))
    results=[analyze(p) for p in files]
    (OUT/'comparison.json').write_text(json.dumps(results,indent=2))
    for a in results:print(a['capture'],a['frames'],a['changed'],a['fast_recovery_reverse'],a['worse_minimum'],a['new_threshold_crossings'],a['post_hoc_16s'])
