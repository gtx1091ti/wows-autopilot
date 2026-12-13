"""Coverage audit only, no interpolation or replacement of missing observations."""
import json
from pathlib import Path
from collections import defaultdict

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'output/wp-reports'


def inventory(folder):
    last_clock=0
    first={}
    previous={}
    gaps=[]
    with (folder/'director-frames.jsonl').open('rb') as frames:
        for raw in frames:
            if not raw.endswith(b'\n'):continue
            f=json.loads(raw)
            own=f.get('own_ship') or {}
            if not f.get('battle_started') or own.get('teamId') is None:continue
            t=f['game_clock']
            last_clock=t
            for e in f.get('visible_ships',[]):
                uid=e.get('uiId')
                if e.get('teamId')==own['teamId'] or not e.get('alive') or uid is None:continue
                m=f['components']['visible_entities'].get(str(uid),{}).get('mapPosition') or {}
                if not m.get('position'):continue
                if uid not in first:first[uid]=t
                elif t-previous[uid]>=5:gaps.append((uid,t))
                previous[uid]=t
    times=defaultdict(set)
    with (folder/'director-projections.jsonl').open('rb') as source:
        for raw in source:
            if b'"distanceToShipBW"' not in raw or not raw.endswith(b'\n'):continue
            q=json.loads(raw)['projection'].get('target_reference') or {}
            if q.get('state')!='observed':continue
            t=q.get('read_finished_game_clock')
            if t is not None:times[q.get('target_ui_id')].add(t)
    for kind,points in [('first',first.items()),('after_gap',gaps)]:
        for uid,t in points:
            if t+2>last_clock:continue
            stamps=sorted(a for a in times[uid] if t<=a<=t+2)
            yield dict(capture=folder.name,uid=uid,t=t,kind=kind,n=len(stamps),
                       span=stamps[-1]-stamps[0] if stamps else 0,
                       max_gap=max((b-a for a,b in zip(stamps,stamps[1:])),default=None))


if __name__=='__main__':
    rows=[]
    for p in sorted((ROOT/'evidence/telemetry/trials').glob('asymmetric-battle-*/director-frames.jsonl')):
        if (p.parent/'director-projections.jsonl').exists():rows.extend(inventory(p.parent))
    counts={}
    for kind in ('first','after_gap'):
        group=[r for r in rows if r['kind']==kind]
        counts[kind]=dict(total=len(group),any_samples=sum(r['n']>0 for r in group),
                          enough_samples=sum(r['n']>=10 for r in group),
                          sufficient_span_and_count=sum(r['n']>=10 and r['span']>=1.75 and r['max_gap']<=.5 for r in group))
    print(counts)
    (OUT/'fresh-observation-coverage.json').write_text(json.dumps(dict(counts=counts,rows=rows)),encoding='utf8')

