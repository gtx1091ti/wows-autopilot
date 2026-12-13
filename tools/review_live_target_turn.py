"""Trace a named observed enemy and overlapping battleship angles along the actually sailed path."""
from collections import Counter
from pathlib import Path
from math import hypot,degrees,atan2
import argparse,json
def rows(p):
    with p.open(encoding='utf8') as fp:
        for line in fp:
            if line.endswith('\n'):yield json.loads(line)
def run(folder,ship_name):
    catalog=json.loads(Path('assets/parameters/13699633/ship-index.json').read_bytes())
    arena=json.loads((folder/'director-public-map.json').read_bytes());w,n=arena['widthKm'],arena['heightKm']
    frames={};identified=set()
    for f in rows(folder/'director-frames.jsonl'):
        own=f['own_ship'];ent=f['components']['visible_entities'];mp=ent.get(str(own['uiId']),{}).get('mapPosition',{})
        if not mp.get('position'):continue
        ox=mp['position']['x'];oy=mp['position']['y'];h=degrees(mp['yaw'])%360
        contacts={};marked=[]
        for s in f['visible_ships']:
            if s['teamId']==own['teamId'] or not s.get('alive'):continue
            uid=str(s['uiId']);p=ent.get(uid,{})
            name=(catalog.get(str((s.get('parameter_binding') or {}).get('parameter_id'))) or {}).get('parameter_name','')
            if name.endswith('_'+ship_name):identified.add(uid)
            point=(p.get('mapPosition') or {}).get('position')
            if not point:continue
            dx=(point['x']-ox)*w;dn=(oy-point['y'])*n;bearing=degrees(atan2(dx,dn))%360
            contacts[uid]=dict(name=name,distance=hypot(dx,dn),bearing=bearing,beam_angle=abs((bearing-h+90)%180-90),kind=s['subtype'])
            if (p.get('target') or {}).get('atbaPriorityTarget') is True:marked.append(uid)
        frames[f['sequence']]=dict(seq=f['sequence'],t=f['game_clock'],h=h,contacts=contacts,marked=marked)
    strategy={};marks=[];shots=[];support={};scope=[]
    for r in rows(folder/'director-training.jsonl'):
        k=r.get('kind')
        if k=='director_strategy':
            p=r['proposal'];s=p['strategy'];l=s.get('engagementLine') or {}
            strategy[r['observed_sequence']]=dict(main=p['execution'].get('fireTarget'),subject=p['tactical'].get('target'),mode=s.get('mode'),reason=s.get('reason'),
                combo=p['tactical'],guard=(s.get('navigationGuard') or {}).get('reason'),ranking=(l.get('targetPriority') or {}).get('ranking',[]),
                basis=(s.get('engagementBasis') or {}).get('posture'))
        if k=='scoped_input' and r['receipt']['kind']=='secondary_lock':
            rec=r['receipt'];marks.append(dict(t=rec['now_game'],seq=rec['observed_sequence'],target=str(rec['secondary_target_id'])))
        if k=='shot_input':shots.append(dict(t=r['input_game_clock'],target=str(r['target_id'])))
        if k=='tactical_decision':
            v=(r.get('navigation') or {}).get('latest_execution_validation') or {}
            support[v.get('source_sequence',r['source_frame'])]=r.get('support_reason')
    if len(identified)!=1:raise ValueError('target identity not uniquely observed')
    uid=next(iter(identified));observed=[];turns=[];active={};prior=None
    for seq,r in frames.items():
        active=strategy.get(seq,active);c=r['contacts'].get(uid)
        if c:
            rank=next((a for a in active.get('ranking',[]) if str(a['id'])==uid),{})
            observed.append(dict(seq=seq,t=r['t'],range=c['distance'],subject=active.get('subject'),main=active.get('main'),
                marked=r['marked'],mode=active.get('mode'),shootable=rank.get('shootable'),tier=rank.get('tier'),
                support=support.get(seq),ranking=active.get('ranking',[]) if prior!=active.get('subject') else []))
        prior=active.get('subject');r['strategy']=active
    all_rows=list(frames.values())
    for i,row in enumerate(all_rows):
        prior_i=i
        while prior_i and row['t']-all_rows[prior_i-1]['t']<=30:prior_i-=1
        old=all_rows[prior_i];rotation=abs((row['h']-old['h']+180)%360-180)
        nearby=sorted((dict(uid=id,**c) for id,c in row['contacts'].items() if c['kind']=='Battleship' and c['distance']<=16),key=lambda c:c['distance'])
        if rotation>=55 and len(nearby)>=2:
            turns.append(dict(start_seq=old['seq'],seq=row['seq'],t=row['t'],heading_before=old['h'],heading_after=row['h'],
                rotation=rotation,nearby=nearby,mode=row['strategy'].get('mode'),goal=row['strategy'].get('subject'),
                start_mode=old['strategy'].get('mode'),start_goal=old['strategy'].get('subject'),guard=row['strategy'].get('guard')))
    first=lambda pred:next((r for r in observed if pred(r)),None)
    def slim(r):return {k:v for k,v in r.items() if k!='ranking'} if r else None
    return dict(entity=uid,name=ship_name,first_visible=slim(first(lambda r:True)),first_in_range=slim(first(lambda r:r['range']<=12.5)),
                first_subject=slim(first(lambda r:str(r['subject'])==uid)),first_main=slim(first(lambda r:str(r['main'])==uid)),
                first_confirmed_mark=slim(first(lambda r:uid in r['marked'])),mark_inputs=marks,shot_inputs=shots,
                states=observed,turns=turns,max_turn=max(turns,key=lambda v:v['rotation'],default=None),
                unmatched_near_target_frames=sum(str(r['main'])==uid and r['range']<=12.5 and uid not in r['marked'] for r in observed))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('folder',type=Path);p.add_argument('ship');p.add_argument('out',type=Path)
    args=p.parse_args();r=run(args.folder,args.ship);args.out.write_text(json.dumps(r,indent=1),encoding='utf8')
    print({k:(v['seq'],round(v['t'],1),round(v['range'],2)) if isinstance(v,dict) and 'range' in v else v for k,v in r.items() if k.startswith('first_') or k=='unmatched_near_target_frames'})
    print('turn',[(t['seq'],round(t['t'],1),round(t['rotation'],1),[(c['name'],round(c['distance'],1),round(c['beam_angle'])) for c in t['nearby']],t['start_mode'],t['mode']) for t in [r['max_turn']] if t])
