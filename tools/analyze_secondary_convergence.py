"""Observed main subject vs confirmed secondary mark, limited to visible contacts in secondary reach."""
from pathlib import Path
from bisect import bisect_right
import argparse,json
from collections import Counter

def read(path):
    with path.open(encoding='utf8') as fp:
        for line in fp:
            if line.endswith('\n'):yield json.loads(line)

def audit(folder):
    orders={};clicks=[];holds=Counter();calibration=Counter()
    for e in read(folder/'director-training.jsonl'):
        kind=e.get('kind')
        if kind=='director_strategy':
            p=e['proposal'];limits=(p['diagnostics'].get('ownWeaponRanges') or {}).get('observation') or {}
            orders[e['observed_sequence']]=(p['tactical'].get('target'),p['execution'].get('fireTarget'),limits.get('secondary_range_km'),p['expiresAt'])
        elif kind=='scoped_input' and e['receipt'].get('kind')=='secondary_lock' and e['receipt'].get('input_inserted') is True:
            clicks.append(e['receipt'])
        elif kind=='tactical_decision':holds[e.get('support_reason') or 'none']+=1
        elif kind=='main_preparation_observation':calibration.update(e.get('waiting_reasons') or [])
    ordered_seq=sorted(orders);episodes=[];episode=None;eligible=aligned=0
    for f in read(folder/'director-frames.jsonl'):
        seq=f['sequence'];t=f['game_clock'];i=bisect_right(ordered_seq,seq)-1
        subject=fire=None;radius=None;group='no_current_order';marked=[];range_km=None
        entities=f['components']['visible_entities'];enemies={str(s['uiId']):s for s in f['visible_ships'] if s.get('alive') and s['teamId']!=f['own_ship']['teamId']}
        if i>=0:
            subject,fire,radius,expiry=orders[ordered_seq[i]]
            wanted=str(fire if fire is not None else subject)
            if t<=expiry and radius and wanted in enemies:
                range_km=(entities.get(wanted,{}).get('distance') or {}).get('distanceToShip')
                marked=[uid for uid in enemies if (entities.get(uid,{}).get('target') or {}).get('atbaPriorityTarget') is True]
                if range_km is not None and 0<range_km<=radius:
                    eligible+=1;group='aligned' if marked==[wanted] else 'mismatch'
                    if group=='aligned':aligned+=1
        if episode and (group!='mismatch' or wanted!=episode['target']):
            episode.update(end_s=t,elapsed_s=t-episode['start_s'],exit=group if group!='mismatch' else 'new_target')
            episodes.append(episode);episode=None
        if group=='mismatch' and episode is None:episode=dict(target=wanted,start_s=t,start_seq=seq,last_s=t,previous_mark=marked,range_start=range_km)
        if episode:episode['last_s']=t
    if episode:
        episode.update(end_s=episode['last_s'],elapsed_s=episode['last_s']-episode['start_s'],exit='end_of_record')
        episodes.append(episode)
    return dict(capture=folder.name,eligible_frames=eligible,confirmed_matching_frames=aligned,episodes=episodes,
                priority_clicks=len(clicks),support_reasons=dict(holds),preparation_waits=dict(calibration),
                scope='Observed UI marker, published orders still within expiry, visible target inside own observed battery range. A mismatched frame is not by itself a legal click opportunity.')
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('folder',type=Path);a.add_argument('output',type=Path);args=a.parse_args()
    result=audit(args.folder);args.output.write_text(json.dumps(result,indent=2),encoding='utf8')
    print(result['eligible_frames'],result['confirmed_matching_frames'],result['priority_clicks'],max((r['elapsed_s'] for r in result['episodes']),default=None))
