"""Attribute opening range during combat to our motion and the selected opponent's motion."""
import argparse
import json
import math
from bisect import bisect_right
from collections import deque
from pathlib import Path
from analyze_secondary_convergence import read


def audit(folder):
    arena=json.loads((folder/'director-public-map.json').read_bytes())
    profile=json.loads((folder/'source-snapshot/output/live-motion-profile.json').read_bytes())
    full_speed=profile['parameters']['propulsion']['max_forward']
    orders={e['observed_sequence']:e['proposal'] for e in read(folder/'director-training.jsonl') if e.get('kind')=='director_strategy'}
    sequences=sorted(orders)
    prev=episode=None;all_runs=[]
    history=deque();crossings=[];outside=None;last_radius=None
    for frame in read(folder/'director-frames.jsonl'):
        t=frame['game_clock'];seq=frame['sequence']
        idx=bisect_right(sequences,seq)-1
        q=orders[sequences[idx]] if idx>=0 else None
        target=q['tactical'].get('target') if q and q['issuedAt']<=t<=q['expiresAt'] else None
        own=frame['own_ship']
        seen={str(s['uiId']) for s in frame['visible_ships'] if s.get('alive') and s['teamId']!=own['teamId']}
        if target is None or str(target) not in seen:
            prev=episode=outside=None;history.clear();last_radius=None;continue
        entities=frame['components']['visible_entities']
        def point(uid):
            p=(entities.get(str(uid),{}).get('mapPosition') or {}).get('position')
            if p:return (p['x']-.5)*arena['widthKm'],(.5-p['y'])*arena['heightKm']
        o=point(own['uiId']);e=point(target)
        if not o or not e:
            prev=episode=outside=None;history.clear();last_radius=None;continue
        r=math.dist(o,e)
        radius=((q['diagnostics'].get('ownWeaponRanges') or {}).get('observation') or {}).get('secondary_range_km')
        delta=None
        if not prev or prev[0]!=target or not 0<t-prev[1]<=1 or radius!=last_radius:
            history.clear();outside=None
        if prev and prev[0]==target and 0<t-prev[1]<=1.0 and r>0:
            _,last,old_o,old_e,old_r=prev;dt=t-last
            direction=[(v+w-x-y)/(r+old_r) for v,w,x,y in zip(e,old_e,o,old_o)]
            own_open=sum((x-y)*b for x,y,b in zip(old_o,o,direction))
            enemy_open=sum((x-y)*b for x,y,b in zip(e,old_e,direction))
            travel=math.dist(o,old_o)
            own_kn=travel/dt/.0026854
            if own_kn>=.75*full_speed and r>old_r and own_open>0:delta=(own_open,enemy_open)
            if radius and radius==last_radius:
                history.append((last,dt,travel,own_open,enemy_open))
                while history and t-history[0][0]>10.0001:history.popleft()
                if old_r<=radius<r and history:
                    span=sum(h[1] for h in history)
                    outside=dict(sequence=seq,target=target,clock=t,radius_km=radius,lookback_s=span,
                                 own_opened_km=sum(h[3] for h in history),enemy_opened_km=sum(h[4] for h in history),
                                 own_average_kn=sum(h[2] for h in history)/span/.0026854,
                                 mode=q['strategy'].get('mode'),angle=q['tactical'].get('angle'),
                                 observed_outside_s=0.,reentered=False)
                    crossings.append(outside)
                elif outside and r>radius:outside['observed_outside_s']=t-outside['clock']
                elif outside:
                    outside['reentered']=True;outside=None
        if delta:
            if episode is None:
                episode=dict(target=target,first_s=last,start_range_km=old_r,own_opened_km=0.,enemy_opened_km=0.,
                             modes=[],secondary_boundary_crossed=False)
                all_runs.append(episode)
            episode['secondary_boundary_crossed']|=bool(radius and old_r<=radius<r)
            mode=q['strategy'].get('mode')
            if mode not in episode['modes']:episode['modes'].append(mode)
            episode.update(last_s=t,end_range_km=r)
            episode['own_opened_km']+=delta[0];episode['enemy_opened_km']+=delta[1]
        else:
            episode=None
        prev=(target,t,o,e,r)
        last_radius=radius
    runs=[r for r in all_runs if r['last_s']-r['first_s']>=5 and r['end_range_km']-r['start_range_km']>=.25]
    return dict(capture=folder.name,full_speed_reference_kn=full_speed,runs=runs,outward_crossings=crossings,
                scope='Continuous visible principal and unexpired order. Own speed from observed positions >=75% of reference, range increasing and own radial contribution positive. Review candidates only; does not classify an evasion as unnecessary.')


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('folder',type=Path);ap.add_argument('output',type=Path)
    args=ap.parse_args();report=audit(args.folder)
    args.output.write_text(json.dumps(report,indent=2),encoding='utf8')
    print(len(report['runs']),sum(r['secondary_boundary_crossed'] for r in report['runs']))
