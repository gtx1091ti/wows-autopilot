"""Offline matched replay of own-ship forecasts. Never issues game inputs."""
from pathlib import Path
from statistics import median
from math import atan2, degrees, radians, sin, cos, hypot
import sys,json
from dataclasses import replace
from scipy.optimize import linear_sum_assignment
from numpy import percentile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.control_rollout import MotionState,Controls
from tools.score_published_helm_forecasts import audit
from tools.compare_navigation_anchors import load


def recent_rate(history):
    if len(history)!=5:return None
    segments=[]
    for (t,x,n),(u,y,m) in zip(history,history[1:]):
        if not 0<u-t<=.8 or hypot(y-x,m-n)<.005:return None
        segments.append(((t+u)/2,degrees(atan2(y-x,m-n))))
    return ((segments[-1][1]-segments[0][1]+180)%360-180)/(segments[-1][0]-segments[0][0])


def course_delta(history,rate,s,clock):
    if rate is None or s.speed_knots<5 or not 0<=clock-history[-1][0]<=.75:return None
    (t,x,n),(u,y,m)=history[-2:]
    observed=degrees(atan2(y-x,m-n))+rate*(clock-(t+u)/2)
    return (observed-s.heading_deg+s.course_slip_deg+180)%360-180


def collect(folder,models):
    report=audit(folder)
    forecasts={}
    with (folder/'director-training.jsonl').open('rb') as stream:
        for event in map(json.loads,stream):
            f=(event.get('receipt') or {}).get('sent_step_forecast')
            if f:forecasts[f['source_frame']]=f
            if event['kind']=='map_projection_calibration_verified':
                scale=event['calibration']['native_unit_km']
    rates={};history=[];histories={};headings={}
    with (folder/'director-frames.jsonl').open('rb') as stream:
        for frame in map(json.loads,stream):
            point=(frame.get('own_ship') or {}).get('position')
            if not point:
                history=[];continue
            marker=frame['components']['visible_entities'][str(frame['own_ship']['uiId'])]['mapPosition']
            headings[frame['sequence']]=degrees(marker['yaw'])
            history=(history+[(frame['game_clock'],point['x']*scale,point['z']*scale)])[-5:]
            rates[frame['sequence']]=recent_rate(history)
            histories[frame['sequence']]=history
    active=next(m for m in models.values() if m.identity['candidate_sha256']==
                next(iter(forecasts.values()))['motion_identity']['candidate_sha256'])
    samples={}
    load(folder,active,motion_samples=samples)
    records=load(folder,active)
    observed={seq:s for _,seq,s,*_ in records}
    prev={b[1]:(a,b[0]-a[0]) for a,b in zip(records,records[1:]) if b[1]==a[1]+1 and 0<b[0]-a[0]<=.8 and a[5]==b[5]}
    rows=[]
    for w in report['windows']:
        f=forecasts[w['seq']]
        ident=f['motion_identity']
        version=next(k for k,m in models.items() if all(m.identity[p]==v for p,v in ident.items()))
        s=MotionState(**f['anchor_state']); c=Controls(**f['controls'])
        rate=rates[w['seq']]
        angle=radians(s.heading_deg-w['initial_heading_offset_deg'])
        row=dict(capture=folder.name,version=version,seq=w['seq'],h=w['h'],speed=s.speed_knots,
                 rate=rate,rudder=s.rudder_fraction,command=c.rudder,gear=c.telegraph,
                 repeated=w['source_heading_repeated'],right=abs(w['right_error_m']))
        p=f['points'][4*int(w['h'])]
        delta=course_delta(histories[w['seq']],rate,s,f['sent_game_clock'])
        row['course_delta']=delta
        candidates={k:(m,s) for k,m in models.items()}
        sample=samples.get(w['seq'])
        if sample and sample.marker_step_deg is not None:
            candidates['runtime_step']=(active,replace(s,heading_deg=(s.heading_deg+sample.marker_step_deg)%360))
        if row['repeated'] and w['seq'] in observed:
            origin=observed[w['seq']]
            raw_heading=headings[w['seq']]
            correction=(origin.heading_deg-raw_heading+180)%360-180
            row['correction']=correction
            candidates['aligned']=(models[version],replace(s,heading_deg=(s.heading_deg+correction)%360))
            if w['seq'] in prev:
                last,dt=prev[w['seq']]
                carry=active.advance(last[2],last[3],dt)
                step=(carry.heading_deg-last[2].heading_deg+180)%360-180
                row['step']=step
                candidates['carry']=(active,replace(s,heading_deg=(s.heading_deg+step)%360))
                candidates['yaw']=(active,replace(s,yaw_rate_deg_s=carry.yaw_rate_deg_s))
                candidates['both']=(active,replace(s,heading_deg=(s.heading_deg+step)%360,yaw_rate_deg_s=carry.yaw_rate_deg_s))
                candidates['carry_slip']=(active,replace(s,course_slip_deg=carry.course_slip_deg))
        if delta is not None and abs(delta)<=5:
            candidates['course']=(models[version],replace(s,heading_deg=(s.heading_deg+delta)%360))
            candidates['slip']=(models[version],replace(s,course_slip_deg=s.course_slip_deg-delta))
        for label,(model,q) in candidates.items():
            for _ in range(4*int(w['h'])):q=model.advance(q,c,.25)
            dx=1000*(q.x-p['x']);dn=1000*(q.north-p['north'])
            if label==version and hypot(dx,dn)>1e-5:raise ValueError('cannot reproduce saved forecast')
            right=w['right_error_m']+dx*cos(angle)-dn*sin(angle)
            forward=w['forward_error_m']+dx*sin(angle)+dn*cos(angle)
            row[label]=hypot(right,forward)
        rows.append(row)
    return rows


def cost(a,b):
    if (a['capture'],a['h'],a['gear'])!=(b['capture'],b['h'],b['gear']):return 1e6
    if a['rate'] is None or b['rate'] is None:return 1e6
    terms=[]
    for sign in (1,-1):
        if a['command']!=sign*b['command']:continue
        delta=[abs(a['speed']-b['speed'])/3,abs(a['rate']-sign*b['rate'])/.6,
               abs(a['rudder']-sign*b['rudder'])/.2]
        if max(delta)<=1:terms.append(sum(delta))
    return min(terms,default=1e6)


def match(rows):
    a=[r for r in rows if r['repeated']]
    b=[r for r in rows if not r['repeated']]
    if not a or not b:return []
    m=[[cost(x,y) for y in b] for x in a]
    return [(a[i],b[j]) for i,j in zip(*linear_sum_assignment(m)) if m[i][j]<1e6]


def summarize(rows):
    pairs=match(rows)
    directions={}
    for repeated in (True,False):
        eligible=[r for r in rows if r['repeated']==repeated and 'course' in r]
        if eligible:
            directions['repeated' if repeated else 'other']=dict(n=len(eligible),
                median_distance_m={k:median(r[r['version'] if k=='original' else k] for r in eligible)
                                   for k in ('original','course','slip')})
    comparison={}
    for method in ('aligned','yaw','carry_slip','both','runtime_step'):
        corrected=[r for r in rows if method in r]
        if corrected:
            comparison[method]=dict(n=len(corrected),median_p95_m={
                k:percentile([r[r['version'] if k=='original' else k] for r in corrected],[50,95]).tolist()
                for k in ('original',method)})
    return dict(n=len(rows),matched=len(pairs),direction_test=directions,comparison=comparison,
                matched_right_m=[median(p[i]['right'] for p in pairs) for i in (0,1)] if pairs else [],
                paired_gap_m=median(a['right']-b['right'] for a,b in pairs) if pairs else None,
                larger=sum(a['right']>b['right'] for a,b in pairs),
                distance_m={k:median(r[k] for r in rows) for k in ('v8','v9')},
                pairs=[(a['capture'],a['seq'],b['seq']) for a,b in pairs])


if __name__=='__main__':
    base=ROOT/'output/wp-reports'
    models={k:load_shared_motion(ROOT,candidate_path=f'output/controlled-motion-candidate-{k}.json')[0]
            for k in ('v8','v9')}
    captures=json.loads((base/'motion-20261212-four-runs.json').read_bytes())['captures']
    rows=[r for case in captures for r in collect(ROOT/'evidence/telemetry/trials'/case['capture'],models)]
    groups={}
    for h in (1,3,5):
        for version in ('v8','v9','all'):
            group=[r for r in rows if r['h']==h and version in ('all',r['version'])]
            result=summarize(group)
            groups[f'{h}-{version}']=result
            print(h,version,{k:v for k,v in result.items() if k!='pairs'})
    (base/'matched-helm-20261212.json').write_text(json.dumps(dict(groups=groups,rows=rows),indent=2),encoding='utf8')

