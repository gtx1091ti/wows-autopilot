"""Replay minimap handoffs. Read current observations before scoring against later positions."""
import gzip
import json
import math
import sys
from pathlib import Path
from collections import deque,defaultdict

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.surface_ship_facts import load_surface_catalog
from wows_autopilot.foundation_replay_bridge import signed

FOLDER=ROOT/'output/wp-reports'
K=.0026854


def baseline(history,prior,t,x,n,h,upper):
    history.append((t,x,n,h))
    while len(history)>2 and t-history[1][0]>3:history.popleft()
    start=history[0]
    dt=t-start[0]
    if dt>=1.5:
        vx=(x-start[1])/dt
        vn=(n-start[2])/dt
        speed=math.copysign(math.hypot(vx,vn)/K,vx*math.sin(math.radians(h))+vn*math.cos(math.radians(h)))
        if abs(speed)<=upper*1.2:
            prior.update(at=t,speed=speed)
            return speed,signed(h-start[3])/dt,True
        history.clear()
        history.append((t,x,n,h))
    return (prior.get('speed',0.) if 0<=t-prior.get('at',-math.inf)<=3 else 0.),0.,False


def displacement(speed,h,yaw,dt):
    # Midpoint integration at the map planner's cadence. No actuator or gun model.
    dx=dn=elapsed=0.
    while elapsed<dt-1e-9:
        step=min(.5,dt-elapsed)
        a=math.radians(h+yaw*(elapsed+.5*step))
        dx+=math.sin(a)*speed*K*step
        dn+=math.cos(a)*speed*K*step
        elapsed+=step
    return dx,dn


def label(track,i):
    t,x,n,h,*_=track[i]
    for j in range(i+1,len(track)):
        u,X,N,H,index=track[j]
        if index!=track[i][4]+j-i or u-track[j-1][0]>.8:return None
        if u-t>=3:
            v,x0,n0,h0,_=track[j-1]
            f=(t+3-v)/(u-v)
            return x0+f*(X-x0)-x,n0+f*(N-n0)-n,signed(h0+f*signed(H-h0)-h)
    return None


def replay(record,catalog,production=None):
    frames=record['frames']
    tracks=defaultdict(list)
    for index,(_,t,ships) in enumerate(frames):
        for uid,pid,ally,x,n,h in ships:
            if not ally:tracks[(uid,pid)].append((t,x,n,h,index))
    for (uid,pid),track in tracks.items():
        if str(pid) not in catalog:continue
        bound=max(45,catalog[str(pid)]['base_speed_knots']*1.2)
        history,short=deque(),deque()
        prior={}
        engine=production() if production else None
        for i,(t,x,n,h,index) in enumerate(track):
            prev=track[i-1] if i else None
            gap=t-prev[0] if prev else None
            absent=prev is not None and index-prev[-1]>1
            if not prev or gap>3. or absent:
                short.clear()
                if not prev:kind='first'
                elif not absent:kind='record_gap'
                elif frames[index-1][1]-prev[0]>=5:kind='long'
                else:kind='short'
                start=t
                discontinuity=gap
            if prev and absent and frames[index-1][1]-prev[0]>=5:history.clear()
            old=baseline(history,prior,t,x,n,h,bound)
            short.append((t,x,n,h))
            while len(short)>2 and t-short[1][0]>3:short.popleft()
            age=t-start
            candidates={'old':old[:2]}
            if engine is not None:
                if prev and absent and frames[index-1][1]-prev[0]>=5:engine=production()
                value=engine.observe(t,x,n,h,bound,catalog[str(pid)]['base_speed_knots'],
                                     frames[index-1][1] if index else None)
                candidates['runtime']=value[:2]
            else:
                for k,minimum in [('half',.45),('one',.95)]:
                    if age<minimum or age>=1.5 and kind!='short':
                        candidates[k]=old[:2]
                        continue
                    q=short[0]
                    dt=t-q[0]
                    dx,dn=x-q[1],n-q[2]
                    speed=math.copysign(math.hypot(dx,dn)/K/dt,dx*math.sin(math.radians(h))+dn*math.cos(math.radians(h)))
                    if abs(speed)>bound or speed==0:
                        candidates[k]=old[:2]
                    else:
                        candidates[k]=(speed,0 if age<1.5 else signed(h-q[3])/dt)
            if age>=4 or kind=='record_gap':continue
            actual=label(track,i)
            if actual is None:continue
            dx,dn,dh=actual
            row=dict(split=record['split'],capture=record['capture'],seq=frames[index][0],uid=uid,pid=pid,
                     kind=kind,gap=discontinuity,age=age,measured=old[2],speed3=math.hypot(dx,dn)/K/3)
            if engine is not None:row['estimate']=value[2]
            for k,(speed,yaw) in candidates.items():
                dx1,dn1=displacement(speed,h,0,3)
                dx2,dn2=displacement(speed,h,max(-2.5,min(2.5,yaw)),3)
                row[k]=dict(speed=speed,yaw=yaw,hold_m=1000*math.hypot(dx1-dx,dn1-dn),
                            turn_m=1000*math.hypot(dx2-dx,dn2-dn),angle=abs(signed(dh-yaw*3)))
            yield row


def summarize(rows):
    groups={}
    for kind in ('first','long','short'):
        for name,lo,hi in [('start',0,.45),('second',.45,.95),('third',.95,1.5),('mature',1.5,4)]:
            g=[r for r in rows if r['kind']==kind and lo<=r['age']<hi]
            if not g:continue
            groups[kind+'_'+name]=dict(n=len(g),measured=sum(r['measured'] for r in g),
                **{k:{metric:np.percentile([r[k][metric] for r in g],[50,95]).round(2).tolist()
                   for metric in ('hold_m','turn_m','angle')} for k in ('old','half','one','runtime') if k in g[0]})
    return groups


def main():
    catalog=load_surface_catalog(ROOT)['ships']
    import argparse
    from wows_autopilot.foundation_replay_bridge import MapContactMotion
    parser=argparse.ArgumentParser()
    parser.add_argument('--split',choices=['study','check'],default='study')
    parser.add_argument('--runtime',action='store_true')
    args=parser.parse_args()
    rows=[]
    with gzip.open(FOLDER/'navigation-map-frames.jsonl.gz','rt') as stream:
        for line in stream:
            data=json.loads(line)
            if data['split']==args.split:rows.extend(replay(data,catalog,MapContactMotion if args.runtime else None))
    for k,v in summarize(rows).items():
        print(k,v['n'],v['measured'],v['old']['hold_m'],v['runtime']['hold_m'] if args.runtime else v['half']['hold_m'])
    name='navigation-warmup-'+('runtime-' if args.runtime else '')+args.split+'.json'
    (FOLDER/name).write_text(json.dumps(dict(summary=summarize(rows),rows=rows)),encoding='utf8')


if __name__=='__main__':
    main()
