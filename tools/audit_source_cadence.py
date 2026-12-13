"""Offline observation cadence audit, using matched UI captures only."""
from collections import defaultdict
from pathlib import Path
import json
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
REPORT=ROOT/'output/wp-reports'


def compute(folder, rows):
    grouped=defaultdict(list)
    for r in rows:grouped[r['uid']].append(r)
    observed=defaultdict(dict)
    with (folder/'director-training.jsonl').open('rb') as stream:
        for line in stream:
            if b'"kind": "aim"' not in line or not line.endswith(b'\n'):continue
            raw=json.loads(line)
            m=raw['measurement']
            key=m['target_ui_id']
            if key in grouped:
                observed[key][m['observed_game_clock']]=m['position_native'][::2]
    sources=defaultdict(dict)
    with (folder/'director-projections.jsonl').open('rb') as stream:
        for line in stream:
            if b'"distanceToShipBW"' not in line or not line.endswith(b'\n'):continue
            q=json.loads(line)['projection'].get('target_reference') or {}
            uid=q.get('target_ui_id')
            t=q.get('read_finished_game_clock')
            if uid not in observed or t not in observed[uid] or q.get('state')!='observed':continue
            mp=q.get('map_position') or {}
            if not mp.get('position') or mp.get('yaw') is None:continue
            own=q['own_position_native']
            sources[uid][t]=(q['distance']['distanceToShipBW'],own['x'],own['z'],mp['yaw'],
                             mp['position']['x'],mp['position']['y'],*observed[uid][t],
                             q['screen']['position']['x'],q['screen']['position']['y'])
    for uid,windows in grouped.items():
        for r in windows:
            times=sorted(t for t in observed[uid] if r['t']-r['span']-1e-7<=t<=r['t'])
            if len(times)!=r['samples'] or any(t not in sources[uid] for t in times):continue
            x=np.array([sources[uid][t] for t in times])
            t=np.array(times)-times[-1]
            d=np.diff(x,axis=0)
            def updates(cols):return int(np.count_nonzero(np.any(d[:,cols]!=0,axis=1)))+1
            z=np.column_stack((np.ones(len(t)),t,t*t))
            def residual(y):return (y-z@np.linalg.lstsq(z,y,rcond=None)[0])*30
            pos=x[:,6:8]
            los=pos-x[:,1:3]
            los/=np.linalg.norm(los,axis=1)[:,None]
            radial=(residual(pos)*los).sum(axis=1)
            dr=residual(x[:,0])
            own_r=(residual(x[:,1:3])*los).sum(axis=1)
            jitter=((d[:,6:8]*los[1:]).sum(axis=1))*30
            mask=d[:,0]==0
            def rms(y):return float(np.mean(y*y)**.5)
            row={k:r[k] for k in ('capture','uid','t','cold','band','samples','yaw_rate','error','centre3') if k in r}
            row.update(ranges=updates([0]),own=updates([1,2]),directions=updates([3]),
                       map_xy=updates([4,5]),screen=updates([8,9]),same=int(mask.sum()),
                       same_while_own_moves=int(np.sum(mask&np.any(d[:,1:3]!=0,axis=1))),
                       same_while_marker_moves=int(np.sum(mask&np.any(d[:,8:10]!=0,axis=1))),
                       radial_m=rms(radial),range_m=rms(dr),own_m=rms(own_r),
                       remainder_m=rms(radial-dr-own_r),range_only_gap_m=rms(radial-dr),
                       max_radial_jump_m=float(max(abs(jitter))))
            yield row


def summary(rows):
    if not rows:return {'n':0}
    totals=lambda name:sum(r[name] for r in rows)
    pair=lambda key:[round(float(v),4) for v in np.percentile([r[key] for r in rows],[50,95])]
    energy=lambda k:sum(r[k]**2 for r in rows)
    return dict(n=len(rows),adjacent=totals('samples')-len(rows),repeated=totals('same'),
                repeated_with_own_change=totals('same_while_own_moves'),
                repeated_with_screen_change=totals('same_while_marker_moves'),
                repeated_windows=sum(r['same']>0 for r in rows),
                range_energy_residual=round(energy('range_only_gap_m')/energy('radial_m'),6),
                combined_energy_residual=round(energy('remainder_m')/energy('radial_m'),6),
                **{k:pair(k) for k in ('samples','ranges','own','directions','map_xy','screen','radial_m',
                                      'range_m','own_m','remainder_m','max_radial_jump_m')})


if __name__=='__main__':
    data=json.loads((REPORT/'motion-noise-audit.json').read_bytes())['rows']
    groups=defaultdict(list)
    for r in data:groups[r['capture']].append(r)
    rows=[]
    for name,subset in groups.items():
        rows.extend(compute(ROOT/'evidence/telemetry/trials'/name,subset))
    allrows=[r for r in rows if not r['cold']]
    results=dict(all=summary(allrows),cold=summary([r for r in rows if r['cold']]),
                 fast=summary([r for r in allrows if r['band']=='30+']),
                 fast_turn=summary([r for r in allrows if r['band']=='30+' and r['yaw_rate']>=2]),
                 without_repeats=summary([r for r in allrows if r['same']==0]))
    print(len(rows),len(data),results['all'])
    (REPORT/'source-cadence.json').write_text(json.dumps(dict(summary=results,rows=rows),allow_nan=False),encoding='utf8')

