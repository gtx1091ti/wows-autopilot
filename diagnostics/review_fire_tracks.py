"""Offline chronological validation against a saved *plain* 13699633 shot stream.

Input roster: a verified manifest with build, sha256, map, width_km, height_km,
own (vehicle ID), and contacts [{uid,vehicle,parameter,kind,enemy}]. Only
numerical ship identities are needed. --deliveries optionally replays the
observed byte batches with recv (wall seconds), end (file offset), latest.
An encrypted archive or an unbound stream is never accepted.
"""
from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
import collections
import gzip
import hashlib
import json
import math
from pathlib import Path
import struct
import sys
from types import SimpleNamespace

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.artillery_packets import BUILD, METRES, Round, aim_estimate, batch, gun_event
from wows_autopilot.enemy_battery import delta
from wows_autopilot.live_replay_stream import RawPacketDecoder
from wows_autopilot.fire_ledger import FireLedger,Contact,TERMINAL_LAG_S,exposure_point
from wows_autopilot.game_visibility import TerrainColumns
from wows_autopilot.fire_watch import hull_for
from wows_autopilot.surface_ship_facts import load_surface_catalog


def percentiles(values):
    if not values:
        return None
    return {k:round(float(v),4) for k,v in zip(('p50','p90','p99','max'),np.percentile(values,[50,90,99,100]))}


def deliveries(data, events, path):
    if path is None:
        # Idealized packet-time clock. No information to the right of a
        # delivery boundary is accessible to the runtime accumulator.
        pending=[]
        for p in events:
            if pending and p.clock>pending[0].clock:
                yield pending[0].clock,pending
                pending=[]
            pending.append(p)
        if pending:
            yield pending[0].clock,pending
        return
    decoder=RawPacketDecoder()
    offsets=collections.deque(maxlen=60)
    prev=0
    now=0.
    with path.open('rb') as f:
        for line in f:
            row=json.loads(line)
            if row.get('k')!='batch':
                continue
            end=row['end']
            if not prev<end<=len(data):
                raise ValueError('nonmonotone delivery interval')
            packets=decoder.feed(data[prev:end])
            prev=end
            if not packets:
                continue
            if abs(packets[-1].clock-row['latest'])>.001:
                raise ValueError('delivery log does not match this stream')
            offsets.append(row['recv']-row['latest'])
            now=max(now,row['latest'],row['recv']-min(offsets))
            yield now,packets
    if prev!=len(data):
        raise ValueError('incomplete delivery log')


def azimuth_validation(packets,classes,arrivals=None):
    """Cross-check one earlier command against a later main-battery group."""
    hints=collections.defaultdict(list)
    actions=collections.defaultdict(list)
    groups={}
    sync=collections.Counter()
    for i,p in enumerate(packets):
        available=arrivals[i] if arrivals is not None else p.clock
        item=gun_event(p)
        if item and item[0] in classes:
            e,op,value=item
            if op in ('aim','appear'):
                hints[e].append((p.clock,aim_estimate(value),available))
            elif op=='sync':
                sync['total']+=1
                sync['nonzero_reload_raw']+=int(value[4]!=0)
            elif op=='fire':
                actions[e].append((p.clock,value))
        elif p.kind==4 and len(p.payload)==4:
            e=struct.unpack('<I',p.payload)[0]
            if e in classes:
                hints[e].append((p.clock,None,available))
        for s in batch(p):
            if isinstance(s,Round) and s.owner in classes and s.mount is not None:
                groups.setdefault((s.owner,s.group,s.ammo),[]).append(s)
    out={}
    for lead in (0.,1.,2.):
        total=0
        buckets=collections.defaultdict(list)
        sizes=collections.Counter()
        for (e,group,ammo),rounds in groups.items():
            first=rounds[0]
            if ammo not in classes[e].ammo['main']:
                continue
            # Use an earlier matching mask if one was present, never the
            # projectile's timestamp to manufacture preparation time.
            masks=[t for t,bits in actions[e] if 0<=first.clock-t<=.75 and bits&(1<<first.mount)]
            t=(max(masks) if masks else first.clock)-lead
            total+=1
            sizes[classes[e].kind]+=1
            h=hints[e]
            i=bisect_left(h,t,key=lambda v:v[0])
            # A packet may have an earlier event timestamp yet still be
            # waiting in the client buffer when a forecast would be issued.
            while i and h[i-1][2]>=t:
                i-=1
            if not i:
                continue
            stamp,current,_=h[i-1]
            if current is None or not 0<=t-stamp<=2.5:
                continue
            vx=sum(s.target[0]-s.start[0] for s in rounds)
            vz=sum(s.target[2]-s.start[2] for s in rounds)
            error=abs(delta(current[0],math.degrees(math.atan2(vx,vz))))
            buckets[classes[e].kind].append(error)
            buckets['all'].append(error)
        sizes['all']=total
        out[str(lead)]={k:dict(groups=n,usable=len(buckets[k]),within_5deg=sum(v<=5 for v in buckets[k]),
                              error_deg=percentiles(buckets[k])) for k,n in sizes.items()}
    return dict(by_lead_s=out,sync=dict(sync))


def resolve_run(path, manifest, observed=None):
    data=path.read_bytes()
    if manifest['build']!=BUILD or manifest['sha256']!=hashlib.sha256(data).hexdigest():
        raise ValueError('build or stream hash mismatch')
    decoder=RawPacketDecoder()
    packets=decoder.feed(data)
    if not packets:
        raise ValueError('empty stream')
    contacts=[Contact(**s) for s in manifest['contacts']]
    own,=[s for s in contacts if s.vehicle==manifest['own'] and not s.enemy]
    terrain=TerrainColumns(ROOT,BUILD)
    terrain.bind(SimpleNamespace(map_name=manifest['map'],map_width_km=manifest['width_km'],
                                  map_height_km=manifest['height_km']))
    if terrain.grid is None:
        raise ValueError('unverified map')
    catalog=load_surface_catalog(ROOT)['ships']
    ledger=FireLedger(own.vehicle,hull=hull_for(own.parameter,catalog),field=terrain)
    # Static roster is stipulated here to isolate the kinematic errors.
    # A second validation with actual frame-by-frame visibility is needed
    # to measure the delay between a spawn and a confirmed identification.
    ledger.bind(contacts,0.)
    log=[]
    arrivals=[]
    latest=0.
    for now,rows in deliveries(data,packets,observed):
        arrivals.extend([now]*len(rows))
        # Track motion continuously even if there is no new weapon packet.
        ledger.update(rows,now)
        if any(r.issued is None for r in ledger.rounds.values()):
            ledger.view(now)
        log.extend(dict(received=now,**v) for v in ledger.drain())
        latest=now
    if len(arrivals)!=len(packets):
        raise ValueError('mismatched packet and arrival counts')
    # This is intentionally the first point at which future truth is read.
    observations=[]
    for p in packets:
        if p.kind==44 and len(p.payload)==32:
            e,parent,x,y,z=struct.unpack_from('<IIfff',p.payload)
            if e==own.vehicle and not parent:
                observations.append((p.clock,x*METRES,z*METRES))
    if len(observations)<2:
        raise ValueError('no own track')
    def truth(t):
        i=bisect_right(observations,t,key=lambda a:a[0])
        if not 0<i<len(observations):
            return None
        (t0,x0,z0),(t1,x1,z1)=observations[i-1:i+1]
        if t1-t0 > .8 or t1<=t0:
            return None
        w=(t-t0)/(t1-t0)
        return x0+(x1-x0)*w,z0+(z1-z0)*w
    issued={}
    matched=[]
    for row in log:
        if row['event']=='round':
            issued[row['vehicle'],row['sid']]=row
        if row['event']!='end':
            continue
        first=issued.pop((row['vehicle'],row['sid']))
        living=row['clock']<=manifest.get('own_alive_until_s',math.inf)
        obs=truth(row['clock']) if living else None
        x,y,z=row['point_m']
        actual=None if obs is None else math.hypot(obs[0]-x,obs[1]-z)
        point=first['target_m']
        estimate=first['prediction'] or {}
        open_path=estimate.get('if_clear') or estimate
        end_at=open_path.get('point_m')
        # Freeze the exposure branch using only launch-time evidence.
        # This does not retroactively select whichever point was closest.
        risk=exposure_point(estimate)
        risk_at=risk.get('point_m')
        note=dict(owner=row['vehicle'],sid=row['sid'],kind=ledger.enemies[row['vehicle']].kind,own_alive=living,
                  ammo=first['ammo'],role=first['role'],late=first['late'],surface=first.get('surface'),
                  hit_type=row['hit_type'],terminal_distance_m=actual,spawn=first['clock'],
                  before_s=row['clock']-first['received'],pre=first['prediction'],
                  old_horizontal_m=math.hypot(point[0]-x,point[2]-z),
                  old_time_s=abs(first['clock']+first['server_left']/2.7754324584-row['clock']),
                  new_horizontal_m=row.get('horizontal_error_m'),new_time_s=row.get('time_error_s'),
                  without_cover_m=math.hypot(end_at[0]-x,end_at[2]-z) if end_at else None,
                  without_cover_s=(open_path['clock']+TERMINAL_LAG_S-row['clock']) if end_at else None,
                  exposure_horizontal_m=math.hypot(risk_at[0]-x,risk_at[2]-z) if risk_at else None,
                  exposure_time_s=(risk['clock']+TERMINAL_LAG_S-row['clock']) if risk_at else None,
                  past_projected_sea_m=row.get('past_projected_sea_m'),
                  trajectory_cross_m=row.get('cross_track_m'),
                  trajectory_height_m=row.get('height_error_at_observed_distance_m'))
        matched.append(note)

    def score(rows):
        scope=[m for m in rows if m['pre'] and m['before_s']>0]
        def results(k):
            return percentiles([abs(r[k]) for r in scope if r[k] is not None])
        return dict(total=len(rows),causal=len(scope),late=len(rows)-len(scope),
                    horizontal_m=[results('old_horizontal_m'),results('new_horizontal_m')],
                    timing_s=[results('old_time_s'),results('new_time_s')],lead_s=results('before_s'),
                    without_cover_m=results('without_cover_m'),without_cover_s=results('without_cover_s'),
                    exposure_horizontal_m=results('exposure_horizontal_m'),
                    exposure_time_s=results('exposure_time_s'),
                    conditional=sum(bool(e['pre'].get('possible_exposure')) for e in scope),
                    clear_branch=sum('if_clear' in e['pre'] for e in scope),
                    predicted_near=sum(e['pre'].get('miss_m',math.inf)<=300 for e in scope),
                    predicted_zone=sum(e['pre'].get('miss_m',math.inf)<=ledger.near_m for e in scope))
    def paired(k):
        samples=[abs(r[k]) for r in matched if r[k] is not None]
        return dict(n=len(samples),error=percentiles(samples))
    near=[r for r in matched if r['terminal_distance_m'] is not None and r['terminal_distance_m']<=300]
    actual_terrain=[r for r in matched if r['hit_type']==64]
    missing_terrain=sum(r['surface']!='terrain' for r in actual_terrain)
    false_terrain=sum(r['surface']=='terrain' and r['hit_type']!=64 for r in matched)
    bound=[r for r in matched if r['terminal_distance_m'] is not None and r['pre'] and r['before_s']>0]
    new_alerts=[e for e in bound if e['pre'].get('miss_m',math.inf)<=300]
    # A measured interval is an upper bound on the actual reload duration
    # when the opponent delays firing. Never turn this into a timer label.
    previous={}
    intervals=[]
    for e in log:
        if e['event']!='fired' or e['evidence']!='mask':
            continue
        for mount in e['mounts']:
            key=e['vehicle'],mount
            if mount>=len(ledger.enemies[key[0]].spec):
                continue
            cfg=ledger.enemies[key[0]].spec[mount]
            if key in previous:
                interval=e['clock']-previous[key]
                intervals.append((interval,cfg.reload_min,cfg.reload_max,key[0]))
            previous[key]=e['clock']
    scores=dict(schema=1,build=BUILD,stream=manifest['sha256'],map=manifest['map'],
                delivery='recorded byte intervals' if observed else 'ideal packet clock',
                own_parameter=own.parameter,duration_s=latest,unparsed_tail_bytes=len(decoder.buffer),
                own_alive_until_s=manifest.get('own_alive_until_s'),
                after_own_active_period=sum(not r['own_alive'] for r in matched),
                received=dict(ledger.stats),observed_players=len(ledger.enemies),matched=len(matched),
                trajectories=dict(cross_track_m=paired('trajectory_cross_m'),height_m=paired('trajectory_height_m')),
                overall=score(matched),near=score(near),near_main=score([x for x in near if x['role']=='main']),
                near_secondary=score([x for x in near if x['role']=='secondary']),
                near_detected=len(new_alerts),false_300=sum(x['terminal_distance_m']>300 for x in new_alerts),
                terrain=score(actual_terrain),missed_terrain=missing_terrain,false_terrain=false_terrain,
                delay_s=percentiles([v['received']-v['clock'] for v in log if v['event']=='round']),
                observed_at_end=sum(v.get('terminal_on_arrival',False) for v in log),
                rotation=azimuth_validation(packets,ledger.enemies,arrivals),
                reload=dict(n=len(intervals),faster=sum(t<lo-.25 for t,lo,hi,_ in intervals),
                            within_1s=sum(lo-1<=t<=hi+1 for t,lo,hi,_ in intervals),
                            smallest_observed_ratio=min((t/lo for t,lo,hi,_ in intervals),default=None)),
                observations=dict(collections.Counter(e['event'] for e in log)))
    return scores,matched,log


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('stream',type=Path)
    cli.add_argument('bindings',type=Path)
    cli.add_argument('--deliveries',type=Path)
    cli.add_argument('--out',type=Path,required=True)
    args=cli.parse_args()
    summary,pairs,log=resolve_run(args.stream,json.loads(args.bindings.read_bytes()),args.deliveries)
    args.out.mkdir(exist_ok=True,parents=True)
    for name,data in (('summary',summary),('matches',pairs)):
        (args.out/(name+'.json')).write_text(json.dumps(data,indent=2,allow_nan=False)+'\n',encoding='utf8')
    with gzip.open(args.out/'events.jsonl.gz','wt',encoding='utf8') as f:
        for event in log:
            print(json.dumps(event,allow_nan=False,separators=(',',':')),file=f)
    print(summary['map'],summary['received'],summary['near_main'])


if __name__=='__main__':
    main()
