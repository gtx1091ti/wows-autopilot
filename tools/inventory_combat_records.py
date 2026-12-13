"""Inventory original telemetry, retaining evidence for case selection only."""
import json,sys,hashlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]


def inspect(path):
    count=0;first=last=None;ships={};deaths=[];previous={};neutral=[];info={};global_keys=set();sources=set();h=hashlib.sha256()
    for line in path.open('rb'):
        h.update(line)
        try:f=json.loads(line)
        except (ValueError,UnicodeDecodeError):continue
        if not isinstance(f,dict) or 'own_ship' not in f:continue
        count+=1;t=f.get('game_clock');first=t if first is None else first;last=t
        own=f['own_ship'];glob=f.get('components',{}).get('global',{});entities=f.get('components',{}).get('visible_entities',{})
        global_keys.update(glob);sources.add((f.get('session'),f.get('battle_serial')))
        rows=glob.get('battleInfo',[])
        if rows:info={k:rows[0]['data'].get(k) for k in ('mapName','scenario','battleType')}
        cruises={r['data'].get('type'):r['data'] for r in glob.get('cruise',[])}
        if all(cruises.get(k,{}).get('state')==0 for k in (0,1)) and abs(cruises.get(0,{}).get('value',999))<.05:neutral.append((t,f['sequence']))
        for s in f.get('visible_ships',[]):
            if s.get('teamId')==own.get('teamId'):continue
            ident=s.get('uiId');e=entities.get(str(ident),{});health=s.get('health') or {};hp=health.get('health',e.get('health',{}).get('value'))
            alive=bool(s.get('alive')) and e.get('health',{}).get('isAlive') is not False and hp!=0
            distance=e.get('distance',{}).get('distanceToShip')
            row=ships.setdefault(str(ident),{'id':ident,'kind':s.get('subtype'),'parameter_id':s.get('parameter_binding',{}).get('parameter_id'),'first_seen':t,'last_seen':t,'min_km':None,'max_km':None,'min_hp':None,'max_hp':None})
            row['last_seen']=t
            if isinstance(distance,(int,float)) and alive:
                if row['min_km'] is None or distance<row['min_km']:row.update(min_km=distance,min_at=t,min_frame=f['sequence'])
                row['max_km']=max(distance,row['max_km'] or distance)
            if isinstance(hp,(int,float)):
                row['min_hp']=min(hp,row['min_hp'] if row['min_hp'] is not None else hp);row['max_hp']=max(hp,row['max_hp'] or hp)
            if previous.get(ident) is True and not alive:deaths.append({'id':ident,'at':t,'frame':f['sequence'],'hp':hp,'alive_raw':s.get('alive')})
            previous[ident]=alive
    return {'source':str(path.relative_to(ROOT)),'sha256':h.hexdigest(),'frames':count,'first':first,'last':last,'contexts':list(sources),
            'battle':info,'ships':list(ships.values()),'confirmed_death_transitions':deaths,'neutral_first':neutral[0] if neutral else None,'global_components':sorted(global_keys)}


def main():
    paths=[ROOT/'evidence/telemetry/integrated-combat-frames.jsonl',*sorted((ROOT/'evidence/telemetry/trials').glob('*/frames.jsonl'))]
    reports=[]
    for path in paths:
        r=inspect(path);reports.append(r)
        if r['confirmed_death_transitions'] or any((s['min_km'] or 99)<6 for s in r['ships']):
            print(json.dumps({k:r[k] for k in ('source','frames','first','last','ships','confirmed_death_transitions')},ensure_ascii=False),flush=True)
    out=ROOT/'output/combat-record-inventory.json';out.write_text(json.dumps(reports,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'files':len(reports),'frames':sum(r['frames'] for r in reports),'game_inputs':0}),flush=True)


if __name__=='__main__':main()
