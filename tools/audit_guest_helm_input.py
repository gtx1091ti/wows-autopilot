"""Read-only input audit. Distinguish OS insertion from subsequent observed cruise state."""
from collections import Counter
import json
import math
from pathlib import Path
from statistics import median

AXES={'w':(0,1),'s':(0,-1),'q':(1,-1),'e':(1,1)}


def lines(path,filters=()):
    with path.open('rb') as fp:
        for raw in fp:
            if not raw.endswith(b'\n'):continue
            if filters and not any(k in raw[:145] for k in filters):continue
            yield json.loads(raw)


def read_frames(path,until):
    result={}
    for f in lines(path):
        n=f['sequence']
        if n>until:break
        g=f['components']['global']
        c={r['data']['type']:r['data'] for r in g.get('cruise',[])}
        cam=g.get('camera') or []
        if 0 not in c or 1 not in c:continue
        result[n]=dict(t=f['game_clock'],control=[c[i]['state'] for i in (0,1)],
            speed=c[0]['value'],yaw=cam[0]['data'].get('yaw') if cam else None,
            zoom=cam[0]['data'].get('isBinocular') if cam else None,
            animating=cam[0]['data'].get('isAnimating') if cam else None,
            jammed=[bool(c[i].get('jammed')) for i in (0,1)])
    return result


def audit(folder,until=10**8):
    frames=read_frames(folder/'director-frames.jsonl',until)
    if not frames:return {'state':'no cruise frames'}
    latest=max(frames)
    keys=[];mouse=[];lifecycle=[];shift=[]
    cursor=0
    intentions={};carried={};same_order={}
    for e in lines(folder/'director-training.jsonl',(b'scoped_input',b'departure_activation',
                b'input_focus_',b'input_owner_',b'acknowledged_navigation_step',b'tactical_decision')):
        k=e['kind'];r=e.get('receipt',{})
        cursor=max(cursor,e.get('source_frame') or r.get('observed_sequence') or 0)
        if k in ('tactical_decision','acknowledged_navigation_step'):
            seq=e.get('source_frame')
            if k=='tactical_decision':
                intentions[seq]=(e.get('navigation') or {}).get('control') or {}
            action=e.get('input') or {}
            for key in (action.get('keys') or [action.get('key')]):
                if key not in AXES:continue
                row=dict(source=e.get('order_frame',seq),desired=action.get('desired') or {})
                (carried if k=='acknowledged_navigation_step' else same_order)[seq,key]=row
        if k=='scoped_input' and r.get('input_inserted'):
            n=r.get('observed_sequence',r.get('source_sequence'))
            if n is None or n>latest:continue
            if r.get('kind')=='camera_mouse':mouse.append(n)
            if r.get('kind')=='camera_key' and r.get('key')=='shift':shift.append(n)
            if r.get('kind')=='navigation_key' and r.get('key') in AXES:
                keys.append((n,r['key'],r))
        elif k.startswith(('input_focus_','input_owner_','departure_activation')) and cursor<=latest:
            lifecycle.append(e)
    # Only the first actual change in this axis counts. Never match a change
    # across a subsequent input on that axis or a frame gap in the journal.
    outcomes=[];attributed=set();mouse_frames=set(mouse)
    zoom_events=[]
    for i,n in enumerate(shift):
        f=frames.get(n)
        if not f or not isinstance(f['zoom'],bool):continue
        stop=min(latest,n+6,shift[i+1] if i+1<len(shift) else latest)
        changed=next((m for m in range(n+1,stop+1) if m in frames and
                      frames[m]['zoom'] is (not f['zoom'])),None)
        zoom_events.append(dict(frame=n,from_zoom=f['zoom'],changed=changed,
            status='matched' if changed else 'pending' if latest<n+6 and stop==latest else 'unchanged'))
    for idx,(n,key,r) in enumerate(keys):
        axis,step=AXES[key]
        start=frames.get(n)
        if not start:continue
        limit=next((j for j,k,_ in keys[idx+1:] if AXES[k][0]==axis),None)
        stop=min(latest,n+8,limit if limit is not None else latest)
        old=start['control'][axis];expected=old+step
        focus=r.get('keyboard_focus') or {}
        status='pending' if latest-n<6 and limit is None else 'unchanged'
        record=dict(frame=n,key=key,prior=old,expected=expected,focus=focus,dwell=r.get('dwell_seconds'),
                    same_frame_mouse=n in mouse_frames,in_zoom=start['zoom'],animating=start['animating'],
                    retry=r.get('opening_retry'),pressed_at=r.get('now_game'))
        source=r.get('source_sequence',n)
        order=carried.get((n,key)) or same_order.get((source,key))
        field=('telegraph','rudder')[axis]
        if order:
            desired=order['desired'].get(field)
            latest_desired=intentions.get(n,{}).get(field)
            record.update(order_frame=order['source'],ordered=desired,
                          same_frame_decision=latest_desired,
                          superseded=bool(order['source']<n and latest_desired is not None
                                         and (latest_desired-old)*step<=0))
        if start['jammed'][axis]:
            status='jammed'
        else:
            for j in range(n+1,stop+1):
                f=frames.get(j)
                if f is None or f['t']-frames[j-1]['t']>1.25:
                    status='journal_gap';break
                if f['jammed'][axis]:
                    status='jammed';break
                if f['control'][axis]!=old:
                    status='matched' if f['control'][axis]==expected else 'unexpected'
                    record.update(observed=f['control'][axis],at_frame=j,frames=j-n,
                                  elapsed_s=round(f['t']-r.get('now_game',start['t']),4))
                    attributed.add((j,axis));break
        outcomes.append(dict(record,status=status))
    unexplained=[]
    for n,frame in frames.items():
        if n-1 not in frames:continue
        for i in (0,1):
            old=frames[n-1]['control'][i];new=frame['control'][i]
            if old!=new and (n,i) not in attributed:unexplained.append([n,i,old,new])
    def counts(items):return dict(Counter(o['status'] for o in items))
    changes=[n for n,f in frames.items() if f['control'][0]!=0]
    full=[n for n,f in frames.items() if f['control'][0]==4]
    yaws=[f['yaw'] for n,f in frames.items() if n<=min(until,50) and f['yaw'] is not None]
    ok=[r for r in outcomes if r['status']=='matched']
    reversals=[]
    for axis in (0,1):
        grouped=[o for o in outcomes if AXES[o['key']][0]==axis]
        for a,b in zip(grouped,grouped[1:]):
            if b['key']!=a['key'] and b['frame']-a['frame']<=2:
                reversals.append([a['frame'],b['frame'],a['key'],b['key']])
    summary=dict(capture=folder.name,first=min(frames),last=latest,mouse=len(mouse),keys=len(outcomes),
        by_key={key:counts([o for o in outcomes if o['key']==key]) for key in AXES},
        status=counts(outcomes),with_mouse=counts([o for o in outcomes if o['same_frame_mouse']]),
        zoom_active=counts([o for o in outcomes if o['in_zoom']]),shift=counts(zoom_events),
        next_frame=sum(o['frames']==1 for o in ok),
        first_gear=changes[0] if changes else None,first_full=full[0] if full else None,
        opening_camera_motion_deg=round(sum(abs(math.degrees(math.remainder(a-b,math.tau))) for a,b in zip(yaws,yaws[1:])),2),
        verified_focus=sum(all(o['focus'].get(k) is True for k in ('available','active','foreground','focus'))
                           and not o['focus'].get('menu') and not o['focus'].get('caret') for o in outcomes),
        median_elapsed_s=median(r['elapsed_s'] for r in ok) if ok else None,
        paired_orders=sum('order_frame' in o for o in outcomes),
        carried_steps=sum(o.get('order_frame',o['frame'])<o['frame'] for o in outcomes),
        same_frame_replaced=sum(o.get('superseded',False) for o in outcomes),
        quick_reversals=len(reversals),
        unpaired=len(unexplained),lifecycle=[e['kind'] for e in lifecycle])
    return dict(summary=summary,keys=outcomes,shift=zoom_events,reversals=reversals,unpaired=unexplained,lifecycle=lifecycle)


if __name__=='__main__':
    import argparse
    ap=argparse.ArgumentParser()
    ap.add_argument('folder',type=Path);ap.add_argument('--until',type=int,default=10**8)
    ap.add_argument('--out',type=Path)
    a=ap.parse_args();report=audit(a.folder,a.until)
    if a.out:a.out.write_text(json.dumps(report,indent=2),encoding='utf8')
    print(json.dumps(report.get('summary',report)))

