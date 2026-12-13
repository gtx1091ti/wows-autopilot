"""Compare plausible water-only paths of a lost battleship with reacquisition and archived own navigation forecasts."""
import argparse
import json
import math
from collections import deque
from pathlib import Path
from statistics import median

from analyze_secondary_convergence import read
from wp14_live_track_monitor import load_field


def water_paths(field, start, velocity, duration):
    speed=math.hypot(*velocity)
    if speed <= 0 or field.at(*start)<=0:
        return []
    heading=math.atan2(*velocity)
    paths=[]
    for offset in (-20,-10,0,10,20):
        path=[start]
        for i in range(1,math.ceil(duration)+1):
            a=heading+math.radians(offset)*min(1,(i-.5)/8)
            x,n=path[-1]
            dest=(x+speed*math.sin(a),n+speed*math.cos(a))
            if (abs(dest[0])>=field.width/2 or abs(dest[1])>=field.height/2 or field.at(*dest)<=0):
                break
            path.append(dest)
        paths.append(path)
    return paths


def distances(paths, age, own):
    i=math.floor(age)
    result=[]
    for path in paths:
        if len(path)<=i+1:
            continue
        position=tuple(a+(b-a)*(age-i) for a,b in zip(path[i],path[i+1]))
        result.append(math.dist(own,position))
    return result


def audit(folder, detailed=None):
    arena=json.loads((folder/'director-public-map.json').read_bytes())
    w,h=arena['widthKm'],arena['heightKm']
    field=load_field(arena['mapName'])
    if field is None:
        return [],[]
    tracks,events,alerts={},[],[]
    for f in read(folder/'director-frames.jsonl'):
        t=f['game_clock']
        entities=f['components']['visible_entities']
        def pos(uid):
            pt=(entities.get(str(uid),{}).get('mapPosition') or {}).get('position')
            return ((pt['x']-.5)*w,(.5-pt['y'])*h) if pt else None
        own=pos(f['own_ship']['uiId'])
        if own is None:
            continue
        for ship in f['visible_ships']:
            uid=ship['uiId']
            if ship['teamId']==f['own_ship']['teamId'] or ship['subtype']!='Battleship' or not ship.get('alive'):
                continue
            xy=pos(uid)
            if xy is None:
                continue
            history=tracks.setdefault(uid,deque())
            if history:
                last,point=history[-1]
                gap=t-last
                span=last-history[0][0]
                if 10<=gap<=75 and span>=2:
                    velocity=tuple((v-b)/span for v,b in zip(point,history[0][1]))
                    paths=water_paths(field,point,velocity,91)
                    ds=distances(paths,gap,own)
                    events.append(dict(id=uid,seq=f['sequence'],gap_s=gap,actual_km=math.dist(own,xy),
                                       plausible_paths=len(ds),median_predicted_km=median(ds) if len(ds)>=2 else None))
                    if detailed==(uid,f['sequence']):
                        seen=set()
                        for row in read(folder/'director-training.jsonl'):
                            v=(row.get('navigation') or {}).get('latest_execution_validation') or {}
                            ts=v.get('validation_game_clock',0)
                            seq=v.get('source_sequence')
                            if row.get('kind')!='tactical_decision' or seq in seen or not (last<ts<t and v.get('allowed')):
                                continue
                            seen.add(seq)
                            minima=[]
                            for tr in v.get('trajectories',[]):
                                samples=[]
                                for p in tr['points']:
                                    if p['seconds']>15:
                                        break
                                    ds=distances(paths,ts-last+p['seconds'],(p['x']-w/2,p['north']-h/2))
                                    if len(ds)>=2:
                                        samples.append(median(ds))
                                if samples:
                                    minima.append(min(samples))
                            if minima and len(minima)==len(v['trajectories']) and max(minima)<5:
                                alerts.append(dict(seq=seq,clock=ts,lead_s=t-ts,worst_branch_closest_km=max(minima)))
                if gap>1:
                    history.clear()
            history.append((t,xy))
            while t-history[0][0]>4.5:
                history.popleft()
    return events,alerts


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folders',nargs='+',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    data={}
    for folder in args.folders:
        events,alerts=audit(folder,(43882,1086) if folder.name.endswith('112035895607Z') else None)
        data[folder.name]=dict(events=events,alerts=alerts)
    args.output.write_text(json.dumps(data,indent=2),encoding='utf8')
    cases=[c for d in data.values() for c in d['events']]
    known=[c for c in cases if c['median_predicted_km'] is not None]
    pairs=[(c['median_predicted_km']<5,c['actual_km']<5) for c in known]
    print('cases',len(cases),'with >=2 water paths',len(known),'hits',pairs.count((True,True)),
          'false alerts',pairs.count((True,False)),'misses',pairs.count((False,True)),
          'unqualified near',sum(c['actual_km']<5 and c['median_predicted_km'] is None for c in cases))
    for d in data.values():
        if d['alerts']:
            print('first warning',d['alerts'][0])
