"""Out-of-ship forecast check on continuous visible tracks; target helm and equipment are unknown."""
import argparse
import json
import math
from bisect import bisect_left
from collections import defaultdict
from pathlib import Path
import numpy as np

from analyze_secondary_convergence import read


def error_at(position,origin,course,speed,omega,dt):
    if abs(omega)<1e-8:
        east=speed*dt*math.sin(course)
        north=speed*dt*math.cos(course)
    else:
        east=speed*(math.cos(course)-math.cos(course+omega*dt))/omega
        north=speed*(math.sin(course+omega*dt)-math.sin(course))/omega
    return 1000*math.dist(position,(origin[0]+east,origin[1]+north))


def assess_segment(rows,radius,errors):
    times=[r[0] for r in rows]
    last_anchor=-math.inf
    for i,(now,position,yaw) in enumerate(rows):
        if now-last_anchor<2:continue
        j=bisect_left(times,now-2.25)
        span=now-times[j]
        if span<1.5:continue
        dx,dn=(a-b for a,b in zip(position,rows[j][1]))
        speed=math.hypot(dx,dn)/span
        if speed<.004:continue
        last_anchor=now
        turn=(yaw-rows[j][2]+math.pi)%(2*math.pi)-math.pi
        omega=turn/span
        course=math.atan2(dx,dn)+turn/2
        bounded=max(-speed/radius,min(speed/radius,omega))
        for horizon in (5,15):
            k=bisect_left(times,now+horizon-.26)
            if k==len(rows) or abs(times[k]-now-horizon)>.26:continue
            dt=times[k]-now
            for label,rate in [('straight',0.),('observed_turn',omega),('radius_bounded',bounded)]:
                errors[horizon,label].append(error_at(rows[k][1],position,course,speed,rate,dt))


def collect(folder,catalog,results):
    arena=json.loads((folder/'director-public-map.json').read_bytes())
    tracks={}
    for f in read(folder/'director-frames.jsonl'):
        t=f['game_clock']
        for s in f['visible_ships']:
            uid=s['uiId'];pid=(s.get('parameter_binding') or {}).get('parameter_id')
            if pid not in catalog or uid==f['own_ship']['uiId'] or not s.get('alive'):continue
            mp=(f['components']['visible_entities'].get(str(uid)) or {}).get('mapPosition') or {}
            if not mp.get('position') or mp.get('yaw') is None:continue
            p=mp['position'];xy=(p['x']*arena['widthKm'],(1-p['y'])*arena['heightKm'])
            rows=tracks.setdefault((uid,pid),[])
            if rows and (t-rows[-1][0]>1 or t<=rows[-1][0]):
                assess_segment(rows,catalog[pid]['turning_radius_km'],results[pid])
                rows.clear()
            rows.append((t,xy,mp['yaw']))
    for (_,pid),rows in tracks.items():
        assess_segment(rows,catalog[pid]['turning_radius_km'],results[pid])


def radius_catalog(records):
    if isinstance(records,list):
        return {r['parameter_id']:r for r in records if 'turning_radius_km' in r}
    catalog={}
    for r in records.values():
        radii={v.get('turning_radius_m') for v in r.get('hull_variants',[])}
        if len(radii)!=1:
            continue
        radius=radii.pop()
        if isinstance(radius,(int,float)) and radius>0:
            catalog[r['parameter_id']]=dict(ship=r['name'],kind=r['kind'],turning_radius_km=radius/1000)
    return catalog


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folders',nargs='+',type=Path)
    parser.add_argument('--catalog',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    catalog=radius_catalog(json.loads(args.catalog.read_bytes())['ships'])
    results=defaultdict(lambda:defaultdict(list))
    for folder in args.folders:collect(folder,catalog,results)
    summary={catalog[pid]['ship']:{f'{h}s_{label}':dict(n=len(values),p50_m=float(np.median(values)),p95_m=float(np.percentile(values,95)))
                                 for (h,label),values in metrics.items()} for pid,metrics in results.items() if metrics}
    args.output.write_text(json.dumps(dict(captures=[f.name for f in args.folders],summary=summary,
        scope='Visible non-player hulls. Constant inferred trends from preceding positions and headings. No actual throttle, rudder, boost state or latency measurement for these ships.'),indent=2),encoding='utf8')
    for name,metrics in summary.items():print(name,metrics.get('15s_radius_bounded'))
