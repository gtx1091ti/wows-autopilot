"""Paired throttle counterfactuals with identical recorded rudder commands and visible contacts."""
import argparse
import json
import math
from pathlib import Path

from wp14_forecast_audit import load_series
from wp14_live_track_monitor import load_field, capsule_clearance
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.control_rollout import Controls


def compare(folder,event):
    read=lambda p:json.loads(p.read_bytes())
    arena=read(folder/'director-public-map.json')
    identity=read(folder/'director-training-summary.json')['motion_model_identity']
    model,bundle=load_shared_motion(folder/'source-snapshot',candidate_path=identity['candidate_path'])
    if bundle['identity']!=identity:raise ValueError('recorded model mismatch')
    series=load_series(folder/'director-training.jsonl')
    states={t:(s,c) for t,s,c in series}
    w,h=arena['widthKm'],arena['heightKm']
    samples=[]
    with (folder/'director-frames.jsonl').open(encoding='utf8') as stream:
        for line in stream:
            f=json.loads(line);t=f['game_clock']
            if t<event['clock']-10:continue
            if t>event['clock']+30:break
            entities=f['components']['visible_entities'];me=f['own_ship']
            contacts={}
            for ship in f['visible_ships']:
                if ship['teamId']==me['teamId'] or not ship['alive']:continue
                mp=(entities.get(str(ship['uiId'])) or {}).get('mapPosition') or {}
                if mp.get('position'):
                    p=mp['position'];contacts[str(ship['uiId'])]=(w*p['x'],h*(1-p['y']),ship['subtype'])
            if event['target'] not in contacts:
                if samples:break
                continue
            if not samples and t not in states:continue
            if samples and t-samples[-1][0]>1:break
            cruise=f['components']['global'].get('cruise') or []
            axes={r['data']['type']:r['data']['state'] for r in cruise}
            if not {0,1}<=axes.keys():break
            own_xy=entities[str(me['uiId'])]['mapPosition']['position']
            samples.append((t,contacts,axes,(w*own_xy['x'],h*(1-own_xy['y']))))
    if len(samples)<2 or samples[0][0]>=event['clock']:raise ValueError('missing pre-crossing anchor')
    initial,applied=states[samples[0][0]]
    field=load_field(arena['mapName'])
    results={}
    for label,gear in [('recorded',None),('hold_initial',applied.telegraph),('down_one',max(-1,applied.telegraph-1))]:
        state=initial;inside=beam=0.;poses=[];peak=0.
        for i,(t,contacts,axes,_) in enumerate(samples):
            x,n,_=contacts[event['target']]
            distance=math.hypot(x-state.x,n-state.north);peak=max(peak,distance)
            poses.append((state.x-w/2,state.north-h/2,state.heading_deg))
            if i+1==len(samples):break
            dt=samples[i+1][0]-t
            if distance<=event['radius_km']:inside+=dt
            for ex,en,kind in contacts.values():
                a=math.degrees(math.atan2(ex-state.x,en-state.north))-state.heading_deg
                if kind=='Battleship' and math.hypot(ex-state.x,en-state.north)<=12 and abs((a+90)%180-90)>=60:
                    beam+=dt;break
            controls=Controls(axes[0] if gear is None else gear,axes[1])
            while dt>1e-9:
                step=min(.1,dt);state=model.advance(state,controls,step);dt-=step
        results[label]=dict(gear=gear,in_range_s=inside,visible_bb_beam_s=beam,peak_range_km=peak,
                            min_shore_km=float(min(capsule_clearance(field,poses))) if field else None)
    observed=sum(samples[i+1][0]-t for i,(t,contacts,_,xy) in enumerate(samples[:-1])
                 if math.dist(xy,contacts[event['target']][:2])<=event['radius_km'])
    return dict(capture=folder.name,sequence=event['sequence'],observed_in_range_s=observed,start=samples[0][0],duration_s=samples[-1][0]-samples[0][0],
                observed_initial_gear=applied.telegraph,results=results)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('events',type=Path);p.add_argument('output',type=Path);args=p.parse_args()
    rows=[compare(Path('evidence/telemetry/trials')/r['capture'],e) for r in json.loads(args.events.read_bytes())
          for e in r['outward_crossings'] if e['own_opened_km']>0]
    args.output.write_text(json.dumps(dict(cases=rows,scope='Recorded enemy positions and held observed rudder schedule. Broadside measures geometric exposure only. In-range time is not actual damage.'),indent=2),encoding='utf8')
    for r in rows:print(r['sequence'],r['duration_s'],r['results'])
