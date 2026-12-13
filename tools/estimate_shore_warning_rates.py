"""Retrospective published warning levels, using motion and independently confirmed contacts as labels."""
from bisect import bisect_left
from collections import Counter,defaultdict
import json,math
from pathlib import Path
import sys
import numpy as np
try:
    from orjson import loads
except ImportError:
    from json import loads
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.collision_state import collision_danger_snapshot,warning_level
from wows_autopilot.land_distance import field_cache_path,read_cached_field
from wows_autopilot.map_visualization import MapVisualizationAssets
from wows_autopilot.static_map_dimensions import load_default_static_maps

def measure(exclude=()):
    folder=ROOT/'evidence/telemetry/trials'
    resolver=MapVisualizationAssets(ROOT);dims=load_default_static_maps()
    samples=defaultdict(dict);geometry={};known={};files=Counter()
    for trial in sorted(folder.iterdir()):
        if trial.name in exclude or not trial.is_dir():continue
        summary=trial/'shore_contact-summary.json'
        label=loads(summary.read_bytes()).get('contact') if summary.is_file() else None
        for name in ('probe-journal-full.jsonl','director-frames.jsonl','frames.jsonl'):
            path=trial/name
            if not path.is_file():continue
            with path.open('rb') as fp:
                for line in fp:
                    f=loads(line)
                    global_parts=(f.get('components') or {}).get('global',{})
                    if 'collisionDanger' not in global_parts:continue
                    snap=collision_danger_snapshot(f);level=warning_level(snap)
                    if level is None:continue
                    own=f.get('own_ship') or {};info=global_parts.get('battleInfo') or []
                    if not info or not own.get('alive'):continue
                    mapname=(info[0].get('data') or {}).get('mapName')
                    session=(f.get('session'),f.get('battle_serial'),mapname)
                    if not all(session):continue
                    if label:known[session]=(label['game_clock'],trial.name)
                    seq=f['sequence'];records=samples[session]
                    if seq in records:continue
                    entity=(f['components'].get('visible_entities') or {}).get(str(own['uiId']),{})
                    m=entity.get('mapPosition') or {};pos=m.get('position') or {}
                    if not {'x','y'}<=pos.keys() or not isinstance(m.get('yaw'),(int,float)):continue
                    if session not in geometry:
                        d=dims.resolve(mapname,frame=f)
                        if not d.get('current_frame_crop_applied'):continue
                        w,h=d['width_km'],d['height_km'];v=resolver.resolve(mapname,frame=f)
                        file=field_cache_path(ROOT,v,w,h)
                        fld=read_cached_field(file) if file and file.is_file() else None
                        if not fld and not mapname.endswith('00_CO_OCEAN'):continue
                        geometry[session]=(w,h,fld)
                    w,h,fld=geometry[session];x=(pos['x']-.5)*w;n=(.5-pos['y'])*h
                    border=min(w/2-abs(x),h/2-abs(n));gap=None
                    if fld:
                        try:gap=min(fld.tips(x,n,math.degrees(m['yaw'])).values())
                        except ValueError:continue
                    records[seq]=(f['game_clock'],level,gap,border,any(e['own_entity_match'] for e in snap.get('observations',[])))
                    files[trial.name]+=1
    battles=[];events=[];den=Counter()
    for key,rec in samples.items():
        obs=sorted(rec.items());times=[v[0] for _,v in obs];contact,tag=known.get(key,(None,None))
        current=None
        for i,(seq,(t,lev,gap,edge,own)) in enumerate(obs):
            den['covered']+=1
            left=bisect_left(times,t-5);right=bisect_left(times,t+5)
            valid=left<i<right<len(obs) and t-times[left]>=4 and times[right]-t<=6 and all(times[j]-times[j-1]<=1.5 for j in range(left+1,right+1))
            negative=False
            if valid and (contact is None or abs(t-contact)>60) and edge>1:
                prev=obs[left][1][2];after=obs[right][1][2]
                negative=gap is None or (min(prev,gap,after)>.3 and gap>=prev-.005 and after>=gap-.005)
            if negative:
                den['nonapproach']+=1
                if lev in (2,3):den['warning_nonapproach']+=1
            if lev in (2,3,4):
                if current is None or t-current['last']>1.5:
                    current=dict(map=key[2],session=key[:2],start=t,last=t,levels=[],firsts={},negative_frames=0,
                                 any_own_match=False,capture=tag)
                    events.append(current)
                current['last']=t;current['any_own_match']|=own
                if lev not in current['levels']:current['levels'].append(lev);current['firsts'][lev]=t
                current['negative_frames']+=int(negative)
            else:current=None
        battles.append(dict(map=key[2],samples=len(obs),label=tag))
        if contact is not None:
            for e in events:
                if e['session']==key[:2]:
                    e['seconds_before_confirmation']={l:contact-ts for l,ts in e['firsts'].items()}
    return dict(counts=den,files=files,battles=battles,episodes=events)
if __name__=='__main__':
    result=measure(sys.argv[1:]);dest=ROOT/'output/wp-reports/WP6-warning-cohort.json'
    dest.write_text(json.dumps(result,indent=2))
    print(result['counts'],len(result['battles']),len(result['episodes']))
