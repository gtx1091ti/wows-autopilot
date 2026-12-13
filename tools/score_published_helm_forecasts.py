"""Score the exact forecast saved with a native input receipt, up to the next successful helm input."""
from bisect import bisect_left
from pathlib import Path
import argparse
import json
import math
from statistics import median
if __package__:
    from .analyze_secondary_convergence import read
else:
    from analyze_secondary_convergence import read


def pose_at(times,poses,clock):
    j=bisect_left(times,clock)
    if j<len(times) and times[j]==clock:return poses[j]
    if not 0<j<len(times) or times[j]-times[j-1]>1:return None
    a,b=poses[j-1:j+1];f=(clock-times[j-1])/(times[j]-times[j-1])
    return a[0]+f*(b[0]-a[0]),a[1]+f*(b[1]-a[1]),a[2]+f*((b[2]-a[2]+180)%360-180)


def pose_errors(origin, predicted, start, actual):
    """Separate the saved initial heading offset from subsequent turn error."""
    dx=1000*(predicted[0]-origin['x']-(actual[0]-start[0]))
    dn=1000*(predicted[1]-origin['north']-(actual[1]-start[1]))
    heading=math.radians(start[2])
    initial=(origin['heading']-start[2]+180)%360-180
    final=(predicted[2]-actual[2]+180)%360-180
    return dict(displacement_error_m=math.hypot(dx,dn),
                forward_error_m=dx*math.sin(heading)+dn*math.cos(heading),
                right_error_m=dx*math.cos(heading)-dn*math.sin(heading),
                heading_error_deg=abs(final),signed_heading_error_deg=final,
                initial_heading_offset_deg=initial,turn_error_deg=(final-initial+180)%360-180)


def before_reorder(f,next_time,times,poses):
    t=f['sent_game_clock']
    if not t<next_time<=t+f['points'][-1]['seconds']:return None
    j=bisect_left(times,next_time)-1
    if j<0 or times[j]<=t:return None
    start=pose_at(times,poses,t)
    if start is None:return None
    horizon=times[j]-t
    points=f['points'];origin=points[0]
    predicted=pose_at([p['seconds'] for p in points],[(p['x'],p['north'],p['heading']) for p in points],horizon)
    if predicted is None:return None
    return dict(seq=f['source_frame'],h=horizon,receipt_gap_s=next_time-t,
                **pose_errors(origin,predicted,start,poses[j]))


def heading_evidence(times,poses,t,end_index):
    """Tag repeated map readings, without inferring a stationary hull or a stale UI."""
    i=bisect_left(times,t)
    if times[i]>t:i-=1
    def repeated(j):
        return (0<j<len(times) and 0<times[j]-times[j-1]<=1
                and poses[j][2]==poses[j-1][2])
    return dict(source_heading_repeated=repeated(i),end_heading_repeated=repeated(end_index))


def breakdown(rows):
    result={}
    for repeated in (True,False):
        group=[r for r in rows if r['source_heading_repeated']==repeated]
        if group:
            metrics=('heading_error_deg','initial_heading_offset_deg','turn_error_deg',
                     'forward_error_m','right_error_m','displacement_error_m','h')
            result['repeated' if repeated else 'changed_or_first']=dict(
                count=len(group),median_absolute={k:median(abs(r[k]) for r in group) for k in metrics})
    return result


def audit(folder):
    receipts=[];proof=None
    for event in read(folder/'director-training.jsonl'):
        r=event.get('receipt') or {}
        if r.get('kind')=='navigation_key' and r.get('input_inserted'):receipts.append(r)
        if event.get('kind')=='map_projection_calibration_verified':
            p=event['calibration']
            if p.get('verified') and p.get('capture_id')==folder.name:proof=p
    if not proof:raise ValueError('verified native scale required')
    times=[];poses=[]
    for f in read(folder/'director-frames.jsonl'):
        own=f.get('own_ship') or {};pos=own.get('position') or {};uid=own.get('uiId')
        mp=(f['components']['visible_entities'].get(str(uid),{}).get('mapPosition') or {})
        if [f['session'],f['battle_serial']]!=proof['context'] or uid!=proof['own_ui_id'] or not own.get('alive'):continue
        if pos.get('x') is None or pos.get('z') is None or mp.get('yaw') is None:continue
        times.append(f['game_clock']);poses.append((pos['x']*proof['native_unit_km'],pos['z']*proof['native_unit_km'],math.degrees(mp['yaw'])))
    rows=[];short=[];published=0;unobserved=0
    receipts.sort(key=lambda r:r['now_game'])
    for i,r in enumerate(receipts):
        f=r.get('sent_step_forecast')
        if not f:continue
        published+=1
        t=f['sent_game_clock']
        if t!=r['now_game'] or f['source_frame']!=r['observed_sequence']:raise ValueError('forecast and receipt mismatch')
        validate_steps(f,receipts,i)
        next_time=receipts[i+1]['now_game'] if i+1<len(receipts) else math.inf
        if t<next_time<=t+f['points'][-1]['seconds']:
            result=before_reorder(f,next_time,times,poses)
            if result is None:unobserved+=1
            else:
                result.update(heading_evidence(times,poses,t,bisect_left(times,next_time)-1))
                short.append(result)
        start=pose_at(times,poses,t)
        if not start:continue
        origin=f['points'][0]
        for point in f['points']:
            h=point['seconds']
            if h not in (1,3,5):continue
            j=bisect_left(times,t+h)
            if j>=len(times) or times[j]>=next_time:break
            actual=pose_at(times,poses,t+h)
            if actual:
                rows.append(dict(seq=f['source_frame'],h=h,
                    **heading_evidence(times,poses,t,j),
                    **pose_errors(origin,(point['x'],point['north'],point['heading']),start,actual)))
    return dict(capture=folder.name,published=published,receipts=len(receipts),windows=rows,
                by_source_heading=dict(before_next_input=breakdown(short),
                    fixed={str(h):breakdown([r for r in rows if r['h']==h]) for h in (1,3,5)}),
                before_next_input=short,unobservable_before_next_input=unobserved)


def validate_steps(forecast,receipts,end):
    axes={'w':('telegraph',1),'s':('telegraph',-1),'e':('rudder',1),'q':('rudder',-1)}
    steps=forecast.get('steps') or []
    if not 1<=len(steps)<=2 or end+1<len(steps):raise ValueError('missing helm step receipts')
    group=receipts[end+1-len(steps):end+1]
    controls=forecast['observed_controls'].copy()
    # The game clock may be identical on both downs. Key identity resolves such ties.
    pending={(s['axis'],s['sent_game_clock']):s['value'] for s in steps}
    if len({s['axis'] for s in steps})!=len(steps):raise ValueError('duplicate helm axis')
    for receipt in group:
        axis,increment=axes[receipt['key']]
        controls[axis]+=increment
        if (receipt['observed_sequence']!=forecast['source_frame'] or
            pending.pop((axis,receipt['now_game']),None)!=controls[axis]):
            raise ValueError('forecast step does not match confirmed key-down receipt')
    if pending or controls!=forecast['controls']:raise ValueError('forecast final controls mismatch')


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('folder',type=Path);ap.add_argument('output',type=Path)
    args=ap.parse_args();result=audit(args.folder)
    args.output.write_text(json.dumps(result,indent=2),encoding='utf8')
    print(result['published'],len(result['windows']))
