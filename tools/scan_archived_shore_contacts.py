"""Find independent contact indications in archived raw game frames."""
from collections import defaultdict, deque, Counter
import json
import math
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
try:
    from orjson import loads
except ImportError:
    from json import loads
from wows_autopilot.collision_state import collision_danger_snapshot, warning_level


def scan():
    trials=ROOT/'evidence/telemetry/trials'
    battles=defaultdict(dict)
    files={}
    for folder in sorted(trials.iterdir()):
        if not folder.is_dir():continue
        for name in ('probe-journal-full.jsonl','director-frames.jsonl','frames.jsonl'):
            path=folder/name
            if not path.is_file():continue
            count=0
            with path.open('rb') as stream:
                for line in stream:
                    frame=loads(line)
                    own=frame.get('own_ship') or {}
                    clock=frame.get('game_clock')
                    if not own or not isinstance(clock,(int,float)) or own.get('alive') is False:continue
                    pos=own.get('position') or {}
                    cruise=next((r['data'] for r in (frame.get('components') or {}).get('global',{}).get('cruise',[]) if (r.get('data') or {}).get('type')==0),{})
                    session=frame.get('session')
                    if not isinstance(session,str):session=json.dumps(session,sort_keys=True)
                    obs=battles[(session,frame.get('battle_serial'))]
                    seq=frame['sequence']
                    if seq not in obs:
                        obs[seq]=(clock,pos.get('y'),cruise.get('value'),cruise.get('state'),
                                  warning_level(collision_danger_snapshot(frame)),folder.name,name)
                    count+=1
            files[f'{folder.name}/{name}']=count
    events=[]
    for key,obs in battles.items():
        last=None
        past=deque()
        for seq,(clock,y,v,gear,warning,folder,name) in sorted(obs.items()):
            if past and clock<past[-1][0]:past.clear()
            while past and clock-past[0][0]>1.000001:past.popleft()
            reasons=[]
            if isinstance(y,(int,float)) and abs(y)>1e-4:reasons.append('raw_y')
            if warning==4:reasons.append('state4')
            if gear is not None and gear>=1 and v is not None:
                series=[*past,(clock,v,gear)]
                for i,(_,before,g) in enumerate(past):
                    if before is not None and before-v>=3 and all(a[2] is not None and b[2] is not None and a[2]<=b[2] for a,b in zip(series[i:],series[i+1:])):
                        reasons.append('drop');break
            past.append((clock,v,gear))
            if not reasons:continue
            if last is None or clock-last['end_clock']>3 or clock<last['end_clock']:
                last=dict(session=key[0],battle=key[1],folder=folder,source=name,start=seq,start_clock=clock,triggers={})
                events.append(last)
            last.update(end=seq,end_clock=clock)
            for r in reasons:last['triggers'].setdefault(r,dict(seq=seq,folder=folder,source=name,y=y,kn=v,gear=gear))
    result=dict(battles=len(battles),unique_frames=sum(map(len,battles.values())),files=files,events=events)
    (ROOT/'output/wp-reports/C1-archived-contact-candidates.json').write_text(json.dumps(result,indent=2))
    print(len(files),len(battles),result['unique_frames'],len(events),Counter(tuple(e['triggers']) for e in events))
    for e in events[:20]:print(e['folder'],e['start'],e['end'],list(e['triggers']))
if __name__=='__main__':scan()
