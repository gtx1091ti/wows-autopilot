"""Check last-seen battleship motion against first observed position after a visibility gap."""
import argparse
import json
from collections import deque
from math import dist
from pathlib import Path

from analyze_secondary_convergence import read


def evaluate(folder):
    arena=json.loads((folder/'director-public-map.json').read_bytes())
    tracks={}
    rows=[]
    for f in read(folder/'director-frames.jsonl'):
        t=f['game_clock']
        entities=f['components']['visible_entities']
        def point(uid):
            p=(entities.get(str(uid),{}).get('mapPosition') or {}).get('position')
            if p:
                return p['x']*arena['widthKm'], (1-p['y'])*arena['heightKm']
        own=point(f['own_ship']['uiId'])
        if not own:
            continue
        for s in f['visible_ships']:
            if not s.get('alive') or s['subtype']!='Battleship' or s['teamId']==f['own_ship']['teamId']:
                continue
            uid=s['uiId']
            p=point(uid)
            if not p:
                continue
            h=tracks.setdefault(uid,deque())
            if h:
                gap=t-h[-1][0]
                span=h[-1][0]-h[0][0]
                if 10<=gap<=75 and 2<=span<=5:
                    old=h[-1][1]
                    projected=tuple(v+(v-w)*gap/span for v,w in zip(old,h[0][1]))
                    rows.append(dict(target=uid,seq=f['sequence'],gap_s=gap,actual_km=dist(own,p),
                                     last_km=dist(own,old),linear_km=dist(own,projected),linear_position_error_km=dist(p,projected)))
                if gap>1:
                    h.clear()
            h.append((t,p))
            while h and t-h[0][0]>4.5:
                h.popleft()
    return rows


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('folders',nargs='+',type=Path)
    p.add_argument('--output',required=True,type=Path)
    args=p.parse_args()
    cases={f.name:evaluate(f) for f in args.folders}
    rows=[r for group in cases.values() for r in group]
    counts={}
    for metric in ['last_km','linear_km']:
        counts[metric]={key:sum((r[metric]<=5,r['actual_km']<=5)==value for r in rows)
                        for key,value in [('true_positive',(True,True)),('false_positive',(True,False)),('false_negative',(False,True)),('true_negative',(False,False))]}
    args.output.write_text(json.dumps(dict(cases=cases,within_five_km=counts),indent=2),encoding='utf8')
    print(len(rows),counts)
