"""Replay UI observations and input timestamps. Report sampled bounds, not server time."""
from bisect import bisect_right
from collections import Counter
import json,statistics,math,sys,argparse
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.sandbox_replay_codec import iter_frames,capture_replay


def distribution(xs):
    xs=sorted(x for x in xs if x is not None)
    if not xs:return {'n':0}
    return dict(n=len(xs),median=round(statistics.median(xs),4),p95=round(xs[math.ceil(.95*len(xs))-1],4),
                max=round(xs[-1],4))


def metrics(folder):
    frames=[];clock={}
    with (folder/'director-frames.jsonl').open('rb') as fp:
        for line in fp:
            f=json.loads(line);g=f['components']['global'];t=f['game_clock']
            if f['probe_sampling']['capture_limits']['id']!=folder.name:raise ValueError('capture mismatch')
            camera=g['camera'][0]['data'] if len(g.get('camera',()))==1 else {}
            state={v['data']['id']:v['data']['state'] for v in g['gun'] if v['data']['type']==0}
            clock[f['sequence']]=t
            frames.append((t,state,camera.get('isBinocular'),camera.get('isAnimating')))
    times=[r[0] for r in frames]
    if any(a>=b for a,b in zip(times,times[1:])):raise ValueError('non-monotone clock')
    ids={}
    for f in iter_frames(capture_replay(folder),with_tracks=False):
        for ship in f.get('sandbox',{}).get('ships',()):ids[ship['id']]=ship['name']
    previous=-math.inf
    aims=[];opens=[];candidates=[];plans=[];shots=[];events=[];secondary=[]
    checks=Counter();aims_ready=[];locks=[];delays=[]
    with (folder/'director-training.jsonl').open('rb') as fp:
        for line in fp:
            e=json.loads(line);k=e['kind']
            if k=='scoped_input':
                receipt=e['receipt']
                if receipt.get('kind') not in ('camera_key','secondary_lock') or not receipt.get('input_inserted'):continue
                t=receipt['now_game']
                if receipt['kind']=='camera_key' and receipt['key']=='shift':
                    i=bisect_right(times,t)
                    if i==0:continue
                    initial=frames[i-1][2]
                    confirmed=next((tt for tt,_,bino,anim in frames[i:i+6]
                        if type(bino) is bool and bino!=initial and anim is False),None)
                    events.append(dict(t=t,into_scope=initial is False,first_settled_sample_s=None if confirmed is None else confirmed-t))
                if receipt['kind']=='secondary_lock':
                    locks.append((t,receipt['secondary_target_id']))
            if k=='support_acknowledgment' and e['action']['kind']=='secondary_lock':
                subject=e['action']['target_id']
                stamp=next((t for t,id in reversed(locks) if id==subject),None)
                if stamp is not None:
                    secondary.append(dict(id=subject,target=ids.get(str(subject)),at=stamp,view=e['action'].get('camera_view'),
                        confirmed=e['confirmed'],delay_s=clock[e['sequence']]-stamp if e['sequence'] in clock else None))
            if k=='camera_phase' and e['phase']=='aim':aims.append((e['game_clock'],e['target_id']))
            if k=='reload_view_preaim_window':opens.append((e['game_clock'],e['reason'],e.get('remaining_seconds')))
            if k=='aim':
                if e['battery_readiness']['minimum_satisfied']:aims_ready.append((e['at'],e['motion']['target_id']))
            if k=='final_plan':plans.append(e['at'])
            if k=='release_check':
                failed=[c for c,ok in e['conditions'].items() if not ok]
                if not failed:candidates.append(e['at'])
                else:checks.update(failed)
            if k!='shot_input' or not e.get('input_inserted'):continue
            t=e['input_game_clock'];target=e['target_id'];guns=e['aimed_ready_guns_before']
            i=bisect_right(times,t)-1
            # Trace the last contiguous run of READY on the actual mounts used.
            start=i
            while start>=0 and guns and all(frames[start][1].get(g)==1 for g in guns):start-=1
            ready=None
            if start>=0 and start<i and any(frames[start][1].get(g)==3 for g in guns) and times[start+1]-times[start]<=1:
                ready=times[start+1]
            aim=next((s for s,id in reversed(aims) if id==target and s>previous),None)
            aligned=next((s for s,id in aims_ready if id==target and s>previous and aim is not None and s>=aim),None)
            shot=dict(number=e['number'],time=t,target=ids.get(str(target)),mounts=guns,ready_sample=ready,
                since_ready_s=t-ready if ready is not None else None,aim_to_click_s=t-aim if aim is not None else None,
                aligned_in_aim_to_click_s=t-aligned if aligned is not None else None,
                final_to_click_s=t-plans[-1] if plans and plans[-1]>previous else None,
                authorized_to_click_s=t-candidates[-1] if candidates and candidates[-1]>previous else None,
                preaim=opens[-1] if opens and opens[-1][0]>previous else None,failed_checks=dict(checks))
            shots.append(shot);checks.clear();previous=t
    for shot in shots:
        t=shot['time']
        close=next((event for event in events if not event['into_scope'] and t<event['t']<=t+2),None)
        shot['close_input_delay_s']=close['t']-t if close else None
    summary={k:distribution([s[k] for s in shots]) for k in ('since_ready_s','aim_to_click_s',
        'aligned_in_aim_to_click_s','final_to_click_s','authorized_to_click_s','close_input_delay_s')}
    summary['shift_to_settled_sample_s']=distribution([v['first_settled_sample_s'] for v in events])
    summary['secondary_ack']=dict(clicks=len(locks),answered=len(secondary),confirmed=sum(s['confirmed'] for s in secondary))
    return dict(capture=folder.name,summary=summary,shots=shots,shifts=events,secondary=secondary,
                scope='READY is first full UI observation on the mounts used. This does not imply alignment, visibility or safe fire. Shift latency includes full-frame sampling.')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('folder',type=Path);p.add_argument('output',type=Path)
    a=p.parse_args();d=metrics(a.folder)
    a.output.write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding='utf8')
    print(d['summary'])

