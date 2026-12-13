"""Join archived probe journals to the compact sandbox by capture/sequence/game clock.

The independent minimap projection is used only for offline unit/origin checks.
Translated forecasts leave the originally issued control programme unchanged.
"""
from collections import defaultdict,Counter
import argparse,json,math,sys
from pathlib import Path
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.score_sandbox_motion import audit
from wows_autopilot.sandbox_replay_codec import iter_frames


def projection(path,capture,unit):
    fits=[];sources=set()
    for line in path.open('rb'):
        packet=json.loads(line)
        if packet.get('capture_id')!=capture:raise ValueError('projection capture mismatch')
        points=packet.get('projection',{}).get('points',[])
        if len(points)<4:continue
        native=[];mapped=[]
        for p in points:
            pos=p.get('world_position_native') or {}
            m=p.get('map_position') or {}
            if not m.get('same_entity_as_screen') or m.get('ui_entity_id')!=p.get('ui_entity_id'):continue
            xy=m.get('position') or {}
            if not ('x' in xy and 'y' in xy and 'x' in pos and 'z' in pos):continue
            native.append((pos['x']*unit,pos['z']*unit))
            mapped.append((xy['x']-.5,.5-xy['y']))
        if len(native)<4:continue
        x,y=np.array(mapped),np.array(native)
        if np.linalg.matrix_rank(x-x.mean(axis=0))<2 or np.min(np.ptp(y,axis=0))<.5:continue
        scale=((x-x.mean(axis=0))*(y-y.mean(axis=0))).sum(axis=0)/((x-x.mean(axis=0))**2).sum(axis=0)
        origin=(y-x*scale).mean(axis=0)
        if np.max(abs(y-origin-x*scale))>.001:continue
        if packet['source_frame'] in sources:continue
        sources.add(packet['source_frame'])
        fits.append([*scale,*origin])
        if len(fits)>=10:break
    if len(fits)<2 or np.max(np.ptp(fits,axis=0))>.01:raise ValueError('inadequate independent origin evidence')
    return np.median(fits,axis=0).tolist()


def inspect(raw,projected):
    with raw.open('rb') as fp:first=json.loads(fp.readline())
    capture=first['probe_sampling']['capture_limits']['id']
    unit=first['world_units']['native_unit_meters']/1000
    w,h,ox,on=projection(projected,capture,unit)
    poses={};last=None;stale=Counter();traces=defaultdict(list)
    damage=[];seen=set();names={};deltas=[];catalog=json.loads((ROOT/'output/live-expanded-ship-catalog.json').read_bytes())['ships']
    for line in raw.open('rb'):
        f=json.loads(line);t=f['game_clock']
        if f['probe_sampling']['capture_limits']['id']!=capture:raise ValueError('mixed raw capture')
        o=f.get('own_ship') or {}
        if not o.get('alive') or not o.get('position'):continue
        entities=f['components']['visible_entities']
        own=entities.get(str(o['uiId']),{})
        m=own.get('mapPosition') or {}
        if not m.get('position') or m.get('yaw') is None:continue
        for ship in f['visible_ships']:
            vehicle=(entities.get(str(ship['uiId']),{}).get('vehicle') or {}).get('id')
            if vehicle:names[vehicle]=(catalog.get(str((ship.get('parameter_binding') or {}).get('parameter_id'))) or {}).get('name',ship['uiId'])
        pos=o['position'];e=pos['x']*unit-ox;n=pos['z']*unit-on
        marker=((m['position']['x']-.5)*w,(.5-m['position']['y'])*h)
        deltas.append(math.dist((e,n),marker)*1000)
        if last and t>last[0] and math.dist((e,n),last[1])/(t-last[0])/.0026854>10:
            stale['moving']+=1
            stale['same_marker']+=marker==last[2]
        last=(t,(e,n),marker)
        poses[f['sequence']]=(t,e,n,marker)
        for torp in f['visible_torpedoes']:
            if torp.get('ownerTeamId')==o['teamId'] or torp.get('ownerTeamId') is None:continue
            p=torp['position'];dx,dn=(p['x']-pos['x'])*unit,(p['z']-pos['z'])*unit
            a=m['yaw']
            traces[(torp['uiId'],torp['shotId'])].append((t,dx*math.sin(a)+dn*math.cos(a),dx*math.cos(a)-dn*math.sin(a)))
        own_id=(own.get('vehicle') or {}).get('id')
        for event in f.get('battle_feedback',{}).get('events',[]):
            if event['event']!='onReceiveDamagesOnShip' or event['sequence'] in seen:continue
            seen.add(event['sequence'])
            args=event['payload'].get('args',[])
            if not own_id or len(args)<2 or args[0]!=own_id:continue
            for entry in args[1].get('items',[]):
                values=entry.get('fields',{})
                if values.get('damage',0)>=1000:
                    damage.append((event['game_clock'],values['damage'],values.get('vehicleID')))
    encounters=[]
    for key,track in traces.items():
        closest=min(track,key=lambda p:math.hypot(p[1],p[2]))
        if math.hypot(*closest[1:])>.4:continue
        encounters.append(dict(id=key,first=track[0][0],last=track[-1][0],closest=closest,
            previous_box_sample=any(abs(a)<=.14 and abs(b)<=.03 for _,a,b in track),
            hull_capsule_sample=any(math.hypot(max(0,abs(a)-(.28205-.0336)),b)<=.0336 for _,a,b in track)))
    return poses,dict(capture=capture,dimensions=[w,h],origin=[ox,on],marker_gap_m=np.percentile(deltas,[50,95,100]).tolist(),
        stale=stale,hostile_tracks=len(traces),encounters=encounters,
        own_damage_over_1k=[dict(t=t,damage=d,source=names.get(id,id)) for t,d,id in damage])


def rescore(path,poses,report,translate):
    w,h=report['dimensions']
    for frame in iter_frames(path,with_tracks=False):
        if frame.get('capture_id')!=report['capture']:raise ValueError('sandbox capture mismatch')
        row=poses.get(frame.get('source_frame'))
        if row is None:continue
        clock,x,n,marker=row
        if abs(clock-frame['game_clock'])>1e-6:raise ValueError('sandbox and native clocks differ')
        board=frame['sandbox']
        ships=[dict(s,x=x/w+.5,y=.5-n/h) if s['team']=='own' else s for s in board['ships']]
        ops=[]
        for op in frame.get('operations') or []:
            f=op.get('sent_step_forecast')
            if f and translate and f.get('position_source') not in ('native_affine','native_settled'):
                _,e0,n0,p=poses[f['source_frame']]
                pts=[dict(q,x=q['x']+e0-p[0],north=q['north']+n0-p[1]) for q in f['points']]
                op=dict(op,sent_step_forecast=dict(f,points=pts))
            ops.append(op)
        arena=dict(board['map'],width_km=w,height_km=h,metric_scale_known=True,metric_scale_source='owned_projection_affine_axes')
        yield dict(frame,sandbox=dict(board,ships=ships,map=arena),operations=ops)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    for name in ('raw','projection','sandbox','output'):ap.add_argument(name,type=Path)
    a=ap.parse_args()
    poses,result=inspect(a.raw,a.projection)
    for method,translate in [('issued',False),('translated',True)]:
        score=audit(rescore(a.sandbox,poses,result,translate))
        result[method]={k:v for k,v in score.items() if k!='windows'}
    a.output.write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding='utf8')
    print(result['stale'],result['hostile_tracks'],result['marker_gap_m'])
    for method in ['issued','translated']:
        print(method,{k:r['position_m'] for k,r in result[method]['metrics'].items()})

