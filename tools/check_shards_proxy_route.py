"""Exact segment/circle intersections along the originally bound 25 km Shards route."""
import json
import math
from datetime import datetime,timezone
from pathlib import Path
import sys
import subprocess

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.static_navigation_map import build_public_navigation_map
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.world_state import WorldBuilder


def blocked_intervals(points,obstacles,margin):
    intervals=[];along=0.;worst=math.inf
    for (x,n),(end_x,end_n) in zip(points,points[1:]):
        dx=end_x-x;dn=end_n-n;length=math.hypot(dx,dn)
        if length==0:continue
        ux=dx/length;un=dn/length
        for c in obstacles:
            ax=c['x']-x;an=c['n']-n;r=c['radiusKm']
            projection=ax*ux+an*un;nearest=max(0,min(length,projection))
            worst=min(worst,math.hypot(ax-nearest*ux,an-nearest*un)-r)
            perp=ax*un-an*ux;disc=(r+margin)**2-perp**2
            if disc<=0:continue
            half=math.sqrt(disc)
            a=max(0,projection-half);b=min(length,projection+half)
            if b>a:intervals.append((along+a,along+b))
        along+=length
    merged=[]
    for a,b in sorted(intervals):
        if merged and a<=merged[-1][1]+1e-8:merged[-1][1]=max(b,merged[-1][1])
        else:merged.append([a,b])
    return dict(total_km=along,minimum_clearance_km=worst,blocked_km=sum(b-a for a,b in merged),intervals=merged)


def run():
    f=ROOT/'evidence/telemetry/trials/director-training-20261206T200802Z'
    bound=json.loads((f/'shards-threequarter-v8-native-route.json').read_bytes())['binding']
    with (f/'probe-journal-full.jsonl').open(encoding='utf8') as stream:
        frame=next(v for v in map(json.loads,stream) if v['sequence']==bound['source_frame'])
    world=WorldBuilder(static_maps=load_default_static_maps()).build(frame,datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc))
    env=build_public_navigation_map(ROOT,world,frame)
    if not env['usable_for_local_navigation']:raise ValueError(env['report']['reason'])
    arena=env['public_map'];points=bound['route_centered_km'];ob=arena['obstacles']
    gap=lambda p:min(math.hypot(p[0]-v['x'],p[1]-v['n'])-v['radiusKm'] for v in ob)
    result=dict(map=arena['mapName'],geometry=env['report']['frozen_map_identity'],source_frame=world.sequence,
                start=points[0],end=points[-1],start_clearance_km=gap(points[0]),end_clearance_km=gap(points[-1]),
                terrain={str(v):blocked_intervals(points,ob,v) for v in (0.,.3,.5)},
                scope='Centerline feasibility only. Any overlap invalidates that exact line; alternate corridors require separate search and a dynamics rollout.')
    script="""const fs=require('fs'),{routeTo,segmentClear}=require('./wows_autopilot/battle_director.js');
    const {map,start,end,margin}=JSON.parse(fs.readFileSync(0,'utf8'));const res=routeTo(start,end,map,margin);
    let last=start,minLength=0,segmentsVerified=true;
    for(const p of res.points){minLength+=Math.hypot(last.x-p.x,last.n-p.n);segmentsVerified&&=segmentClear(last,p,map,margin);last=p;}
    console.log(JSON.stringify({route:res,segmentsVerified,minLength,endMissKm:Math.hypot(last.x-end.x,last.n-end.n)}));"""
    for margin,label in [(1.2,'director_default_route'),(.55,'diagnostic_route_at_055')]:
        result[label]=json.loads(subprocess.run(['node','-e',script],cwd=ROOT,
            input=json.dumps(dict(map=arena,margin=margin,start=dict(zip(('x','n'),points[0])),end=dict(zip(('x','n'),points[-1])))),
            capture_output=True,text=True,check=True).stdout)
    (ROOT/'output/wp-reports/WP3-Shards-proxy-route.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result,indent=2))


if __name__=='__main__':run()
