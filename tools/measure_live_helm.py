"""Measure issued helm pulses, as-issued forecast error and visible engagement geometry from a battle."""
from bisect import bisect_left
from collections import Counter,defaultdict
from pathlib import Path
import argparse,json,math
import numpy as np

def read_rows(path):
    with path.open(encoding='utf8') as stream:
        for line in stream:
            if line.endswith('\n'):yield json.loads(line)

def distribution(values):
    return dict(count=len(values),p50=float(np.percentile(values,50)),p90=float(np.percentile(values,90))) if values else dict(count=0)

def measure(folder):
    arena=json.loads((folder/'director-public-map.json').read_bytes());width=arena['widthKm'];height=arena['heightKm']
    frames=[];by_seq={};receipts=[];decisions={};ranges=[];phases=Counter();events=Counter();errors=Counter();danger=[]
    for f in read_rows(folder/'director-frames.jsonl'):
        own=f['own_ship']['uiId'];entities=f['components']['visible_entities']
        pos=entities.get(str(own),{}).get('mapPosition',{});unit=pos.get('position') or {}
        cruise={c['data']['type']:c['data'] for c in f['components']['global'].get('cruise',[])}
        if 'x' not in unit or 'y' not in unit or 0 not in cruise or 1 not in cruise:continue
        row=dict(seq=f['sequence'],t=f['game_clock'],x=unit['x']*width,n=(1-unit['y'])*height,h=math.degrees(pos['yaw'])%360,
                 speed=cruise[0]['value'],gear=cruise[0]['state'],rudder=cruise[1]['state'],
                 distances={k:v['distance'].get('distanceToShip') for k,v in entities.items() if v.get('distance')})
        by_seq[row['seq']]=len(frames);frames.append(row)
    times=[r['t'] for r in frames]
    for r in read_rows(folder/'director-training.jsonl'):
        kind=r.get('kind','untagged');events[kind]+=1
        if kind=='runtime_error_recovered':errors[str(r.get('error'))]+=1
        if kind=='scoped_input':
            rec=r['receipt']
            if rec.get('input_inserted') is True:events['input_'+str(rec.get('kind'))]+=1
            if rec.get('kind')=='navigation_key' and rec.get('input_inserted') is True:receipts.append(rec)
        if kind=='tactical_decision':
            v=r['navigation'].get('latest_execution_validation') or {}
            if v.get('source_sequence') in by_seq and v.get('trajectories'):
                decisions[v['source_sequence']]=v
        if kind=='director_strategy':
            p=r['proposal'];s=p['strategy'];idx=by_seq.get(r['observed_sequence']);phases[s['mode']]+=1
            if idx is not None:
                target=p['tactical'].get('target');d=frames[idx]['distances'].get(str(target))
                radius=(p['diagnostics'].get('ownWeaponRanges',{}).get('observation') or {}).get('secondary_range_km')
                if d is not None and radius is not None:ranges.append((frames[idx]['t'],str(target),d,radius))
            if (s.get('navigationGuard') or {}).get('reason')=='restore_maneuvering_clearance':danger.append(r['observed_sequence'])
    axes={'w':('gear',1),'s':('gear',-1),'e':('rudder',1),'q':('rudder',-1)}
    acknowledgments=[];paired=defaultdict(list)
    for i,r in enumerate(receipts):
        seq=r['observed_sequence'];key=r['key'];paired[seq].append(key)
        axis,step=axes[key];idx=by_seq.get(seq)
        if idx is None:continue
        expected=frames[idx][axis]+step;at=r['now_game']
        next_sent=next((v['now_game'] for v in receipts[i+1:] if axes[v['key']][0]==axis),math.inf)
        ack=next((v for v in frames[idx+1:] if at<=v['t']<=min(next_sent,at+3.0) and v[axis]==expected),None)
        last_old=at
        if ack:
            for sample in frames[idx+1:by_seq[ack['seq']]]:
                if sample['t']>=at and sample[axis]==frames[idx][axis]:
                    last_old=sample['t']
        acknowledgments.append(dict(seq=seq,key=key,axis=axis,at=at,expected=expected,
                                     ack_seq=ack['seq'] if ack else None,ack_s=ack['t']-at if ack else None,
                                     observed_transition_lower_s=last_old-at if ack else None))
    errors_by_h=defaultdict(list);by_intent=defaultdict(list)
    for seq,v in decisions.items():
        start=by_seq[seq]
        anchor=v.get('validation_game_clock')
        if not isinstance(anchor,(int,float)):continue
        if v['observed_motion'].get('obstructed'):continue
        branches={b['mode']:b for b in v['trajectories']}
        mode='parallel_convergence' if 'parallel_convergence' in branches else 'ack_paced_convergence'
        if mode not in branches:continue
        points=branches[mode]['points']
        for h in (5,15):
            end=bisect_left(times,anchor+h-.25)
            if end>=len(times) or abs(times[end]-anchor-h)>.26:continue
            if any(times[j+1]-times[j]>1.2 for j in range(start,end)):continue
            pred=min(points,key=lambda p:abs(p['seconds']-(times[end]-anchor)))
            actual=frames[end];error=(math.hypot(actual['x']-pred['x'],actual['n']-pred['north'])*1000,
                    abs((actual['h']-pred['heading_degrees']+180)%360-180),abs(actual['speed']-pred['speed_knots']))
            errors_by_h[h].append(error)
            goal=v.get('desired_controls')
            intervening=[decisions[f['seq']]['desired_controls'] for f in frames[start+1:end+1] if f['seq'] in decisions]
            category='changed' if any(other!=goal for other in intervening) else 'steady' if intervening else 'unknown'
            by_intent[h,category].append(error)
    pairs={s:k for s,k in paired.items() if len({axes[key][0] for key in k})==2}
    outcomes=dict(capture=folder.name,map=arena['mapName'],frames=len(frames),keys=len(receipts),paired_frames=len(pairs),
                  first_pairs=list(pairs.items())[:8],acks=acknowledgments,ack_s_by_axis={
                  axis:distribution([a['ack_s'] for a in acknowledgments if a['axis']==axis and a['ack_s'] is not None]) for axis in ('gear','rudder')},
                  ack_timing_scope='Input receipt to observed control notch in game-clock seconds. Lower bound is the last post-input sample with the former notch, or zero. Observation delay includes sampling and client processing. Network RTT is unmeasured.',
                  unmatched=sum(r['ack_seq'] is None for r in acknowledgments),runtime_errors=dict(errors),
                  secondary_clicks=events['input_secondary_lock'],consumable_keys=events['input_consumable_key'],shot_inputs=events['shot_input'],modes=dict(phases),
                  target_range=distribution([d for _,_,d,_ in ranges]),within_secondary=sum(d<=r for _,_,d,r in ranges),
                  range_observations=len(ranges),terrain_recovery_frames=len(set(danger)),
                  as_issued_error={h:{k:distribution([e[i] for e in es]) for i,k in enumerate(('position_m','heading_deg','speed_knots'))} for h,es in errors_by_h.items()},
                  as_issued_by_intent={str(h)+'s_'+tag:{k:distribution([e[i] for e in es]) for i,k in enumerate(('position_m','heading_deg','speed_knots'))} for (h,tag),es in by_intent.items()},
                  scope='As-issued free-motion predictions include later changes of intent, actuator delay and interaction with obstacles. Use WP14 observed-control replay to isolate dynamics. Frame counts are not wall-time fractions.')
    return outcomes
if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('folder',type=Path);parser.add_argument('output',type=Path)
    args=parser.parse_args();r=measure(args.folder);args.output.write_text(json.dumps(r,indent=2),encoding='utf8')
    print({k:r[k] for k in ('frames','keys','paired_frames','unmatched','runtime_errors','shot_inputs','target_range')})
