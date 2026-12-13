"""Replay-to-packet parity on held-back Faroe and per-battle navigation comparison."""
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path
from statistics import median

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'output/wp-reports'
FAROE='asymmetric-battle-20261212T082141684787Z'


def check():
    rows=json.loads((BASE/'navigation-warmup-runtime-check.json').read_bytes())['rows']
    with gzip.open(BASE/'faroe-navigation-warmup.jsonl.gz') as stream:
        packets=[json.loads(line) for line in stream]
    assert all(packet['navigationTerrain']['source']=='field' for packet in packets)
    by_id={(packet['sequence'],int(ship['id'])):ship for packet in packets for ship in packet['visibleEnemies']}
    states=Counter()
    for row in rows:
        if row['capture']!=FAROE or not 320<=row['seq']<=820:continue
        actual=by_id[row['seq'],row['uid']]
        assert actual['motionEstimate']==row['estimate']
        assert actual['speed']==row['runtime']['speed'] and actual['yaw']==row['runtime']['yaw']
        states[actual['motionEstimate']['state']]+=1
    assert len(states)==5
    summary={}
    for kind in ['first','long','short']:
        g=[r for r in rows if r['kind']==kind and .95<=r['age']<1.5]
        grouped=defaultdict(list)
        for row in g:
            grouped[row['capture']].append(row)
        def scores(items,key):
            return median(row[key]['hold_m'] for row in items)
        changes=[r['runtime']['hold_m']-r['old']['hold_m'] for r in g]
        summary[kind]=dict(n=len(g),battles=len(grouped),
            better_battles=sum(scores(items,'runtime')<scores(items,'old') for items in grouped.values()),
            better=sum(d<0 for d in changes),equal=changes.count(0),worse=sum(d>0 for d in changes),
            worse_by_over_30=sum(d>30 for d in changes))
    result=dict(parity=states,per_battle=summary)
    (BASE/'navigation-warmup-parity.json').write_text(json.dumps(result,indent=2),encoding='utf8')
    print(result)


if __name__=='__main__':check()
