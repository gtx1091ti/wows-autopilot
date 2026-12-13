"""Audit recorded live behavior and replay revised decisions without any inputs."""
import json,sys
from pathlib import Path
from math import atan2,degrees,hypot
from datetime import datetime,timezone
from collections import Counter
from types import SimpleNamespace
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.combat_loop import CombatLoop

old=[json.loads(line) for line in (ROOT/'output/training-combat.jsonl').read_text(encoding='utf-8').splitlines()]
by_seq={r['sequence']:r for r in old};base=old[0]['game_clock'];close_angles=[];exposure=0
actions=Counter();last_angle=None;last_time=None;changes_old=changes_new=0;last_old=last_new=None
for row in old:
    action=row.get('input')
    if action:actions[action['kind']]+=1
    m=row['motion'];angles=[]
    for c in row['contacts']:
        dx=c['x']-m['x'];dn=c['north']-m['north']
        if c['kind']=='Battleship' and hypot(dx,dn)<12:
            a=abs((degrees(atan2(dx,dn))-m['heading_deg']+180)%360-180)
            angles.append(min(a,180-a))
    if last_time is not None and last_angle is not None and last_angle>=55:exposure+=row['game_clock']-last_time
    close_angles.extend(angles);last_angle=max(angles) if angles else None;last_time=row['game_clock']

arena={'build':'13699633','map':'IDS_SPACES/00_CO_OCEAN','scenario':'domination_3point','width_km':36.,'height_km':36.}
profile=json.loads((ROOT/'output/live-motion-profile.json').read_text())
c=CombatLoop(profile,arena,ROOT/'assets/parameters/13699633',SimpleNamespace(width=2560,height=1440),
             lambda x,n:not .5<x<35.5 or not .5<n<35.5)
replayed=[];first_camera=None;low_power_old=low_power_new=0
for index,line in enumerate((ROOT/'evidence/telemetry/integrated-combat-frames.jsonl').open(encoding='utf-8')):
    f=json.loads(line);now=datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc)
    if f['sequence'] not in by_seq:continue  # Last observation may precede a failed input with no decision record.
    d=c.prepare(f,f['game_clock'],now);r=by_seq[f['sequence']]
    previous=r['navigation']['control'];current=d['navigation']['control']
    if last_old is not None:changes_old+=previous!=last_old;changes_new+=current!=last_new
    last_old,last_new=previous,current
    if r['current']['telegraph']==4 and r['motion']['speed_knots']>33:
        low_power_old+=r['motion']['engine_power']<profile['parameters']['propulsion']['power_forward']*.5
        low_power_new+=d['motion'].engine_power<profile['parameters']['propulsion']['power_forward']*.5
    if d['view_action'] and first_camera is None:first_camera=f['game_clock']-base
    # Feed only actually recorded submissions to the support acknowledgment
    # ledger. Revised navigation decisions are counterfactual, not executed.
    if (r.get('input') or {}).get('kind') in ('secondary_lock','consumable'):
        c.support.submitted(r['input'],d['world'],f['game_clock'])
    replayed.append({'sequence':f['sequence'],'old_control':previous,'revised_control':current,
                     'revised_auxiliary':d['auxiliary'],'view_action':d['view_action'],'acknowledgments':d['acknowledgments'],
                     'engine_power':d['motion'].engine_power})
    if index%100==0:print('replayed',index,flush=True)

result={'source':'recorded live Ocean training, revised policy replay only','duration_seconds':old[-1]['game_clock']-base,
        'live_decisions':len(old),'live_inputs':dict(actions),'acknowledgments':[e for r in old for e in r['acknowledgments']],
        'maximum_observed_close_battleship_angle_degrees':max(close_angles) if close_angles else None,
        'observed_broadside_seconds_above_55_degrees':exposure,
        'old_recommendation_changes':changes_old,'revised_recommendation_changes':changes_new,
        'old_spurious_low_power_frames_at_full_ahead':low_power_old,
        'revised_low_power_frames_at_full_ahead':low_power_new,
        'first_revised_camera_recovery_seconds':first_camera,
        'new_game_inputs_sent':0,'new_policy_live_verified':False,'unattended_victory_verified':False,
        'limitations':['two supervised camera corrections during original run','original executor exited on focus loss',
                       'counterfactual decisions were evaluated on original trajectory, not a new closed loop'],
        'replay':replayed}
(ROOT/'output/training-combat-review.json').write_text(json.dumps(result,indent=2))
print(json.dumps({k:v for k,v in result.items() if k!='replay'},indent=2))
