"""Observed incoming damage by attacker vehicle ID and exposed ship-seconds."""
from collections import Counter,defaultdict
from pathlib import Path
from bisect import bisect_right
import argparse,json,math,sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.world_state import WorldBuilder
from datetime import datetime,timezone

def collect(folder):
    path=folder/'probe-journal-full.jsonl'
    events={};frames=[];builder=WorldBuilder(static_maps=load_default_static_maps())
    for line in path.open(encoding='utf8'):
        f=json.loads(line)
        feed=f.get('battle_feedback') or {}
        for e in feed.get('events',[]):
            if e.get('event')=='onReceiveDamagesOnShip' and e.get('capture_id')==folder.name:
                events[(e['session'],e['battle_serial'],e['sequence'])]=e
        if not f.get('battle_started') or not f.get('own_ship'):continue
        w=builder.build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc))
        own=next((s for s in w.ships if s.own),None)
        if not own or not own.alive or own.heading_degrees is None or not own.map_xy or not w.map_width_km or not w.map_height_km:continue
        ents=f['components']['visible_entities'];vid=lambda s:(ents.get(str(s.entity_id),{}).get('vehicle') or {}).get('id')
        own_id=vid(own);sources={}
        for s in w.ships:
            if s.team_id==own.team_id or not s.alive or not s.map_xy or vid(s) is None:continue
            dx=(s.map_xy[0]-own.map_xy[0])*w.map_width_km;dn=(own.map_xy[1]-s.map_xy[1])*w.map_height_km
            bearing=math.degrees(math.atan2(dx,dn));angle=abs((bearing-own.heading_degrees+90)%180-90)
            kind=next((v['subtype'] for v in f['visible_ships'] if v['uiId']==s.entity_id),'unknown')
            sources[vid(s)]=(kind,math.hypot(dx,dn),angle)
        covered=(feed.get('enabled') is True and (feed.get('handlers_available') or {}).get('onReceiveDamagesOnShip') is True)
        frames.append((w.game_clock,own_id,sources,w.source_session,w.battle_serial,covered,
                       (feed.get('dropped'),feed.get('truncated'))))
    used=Counter();samples=defaultdict(lambda:[0.,0.,0]);hits=[];exposure=Counter()
    def bin_key(row):
        kind,d,a=row
        return kind,int(d//4)*4,min(75,int(a//15)*15)
    def contribute(prev,nxt):
        dt=nxt[0]-prev[0]
        return 0<dt<=1.5 and prev[5] and nxt[5] and prev[3:]==nxt[3:] and prev[1]==nxt[1]
    for a,b in zip(frames,frames[1:]):
        if contribute(a,b):
            for id,row in a[2].items():
                if id in b[2]:
                    samples[bin_key(row)][0]+=b[0]-a[0]
                    exposure[(id,*bin_key(row))]+=b[0]-a[0]
    times=[r[0] for r in frames]
    assert times==sorted(times)
    for e in events.values():
        i=bisect_right(times,e['game_clock'])-1
        if not 0<=i<len(frames)-1:used['outside_observation']+=1;continue
        a,b=frames[i:i+2];args=e['payload']['args']
        if e.get('payload_truncated') or a[3:5]!=(e['session'],e['battle_serial']) or not contribute(a,b):used['gap']+=1;continue
        if args[0]!=a[1]:used['other_victim']+=1;continue
        for item in args[1].get('items',[]):
            v=item.get('fields',{});id=v.get('vehicleID');damage=v.get('damage')
            if id not in a[2] or id not in b[2] or not isinstance(damage,(int,float)) or damage<=0:
                used['unattributed_or_unobserved']+=1;continue
            kind,d,angle=a[2][id]
            hits.append(dict(event=e['sequence'],clock=e['game_clock'],victim_vehicle=a[1],source_vehicle=id,kind=kind,
                             distance_km=d,angle_deg=angle,damage=damage,type=v.get('type')))
            s=samples[bin_key(a[2][id])];s[1]+=damage;s[2]+=1;used['attributed']+=1
    return dict(capture=folder.name,damage_callbacks=len(events),counts=used,hits=hits,
                exposure_by_vehicle=[dict(source_vehicle=k[0],kind=k[1],distance_from_km=k[2],angle_from_deg=k[3],seconds=t) for k,t in sorted(exposure.items())],
                bins=[dict(kind=k[0],distance_from_km=k[1],angle_from_deg=k[2],ship_seconds=v[0],damage=v[1],items=v[2],
                           damage_per_ship_second=v[1]/v[0] if v[0] else None) for k,v in sorted(samples.items())],
                scope='Observed source vehicle only. No inference of shell type. Exposure requires confirmed handler coverage on consecutive frames.')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('capture');p.add_argument('output',type=Path);args=p.parse_args()
    result=collect(ROOT/'evidence/telemetry/trials'/args.capture)
    args.output.write_text(json.dumps(result,indent=2),encoding='utf8');print(result['damage_callbacks'],result['counts'],len(result['bins']))
