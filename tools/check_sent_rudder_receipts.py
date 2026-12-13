"""Recreate the live single-rudder forecast at archived successful input receipts."""
import argparse
from bisect import bisect_left
from collections import Counter,defaultdict
from dataclasses import replace
import json
import math
from pathlib import Path
import numpy as np
from wp14_forecast_audit import ROOT,load_shared_motion,signed
from wows_autopilot.combat_loop import sent_helm_forecast
from wows_autopilot.control_rollout import MotionState,Controls


def audit(measurement,axis='rudder'):
    capture=measurement['capture'];folder=ROOT/'evidence/telemetry/trials'/capture
    identity=json.loads((folder/'director-training-summary.json').read_bytes())['motion_model_identity']
    model,bundle=load_shared_motion(folder/'source-snapshot',candidate_path=identity['candidate_path'])
    if bundle['identity']!=identity:raise ValueError('archive identity mismatch')
    verdicts=defaultdict(list);receipts=set();observations={}
    for e in map(json.loads,(folder/'director-training.jsonl').open(encoding='utf8')):
        r=e.get('receipt') or {}
        if r.get('input_inserted') is True:receipts.add((r.get('observed_sequence'),r.get('key'),r.get('now_game')))
        v=(e.get('navigation') or {}).get('latest_execution_validation') or {}
        if e.get('kind')=='tactical_decision' and v.get('observed_motion') and v.get('observed_controls'):
            observations[v['source_sequence']]=v
        if e.get('kind')=='tactical_decision' and v.get('allowed'):verdicts[v['source_sequence']].append(v)
    arena=json.loads((folder/'director-public-map.json').read_bytes());poses=[]
    for f in map(json.loads,(folder/'director-frames.jsonl').open(encoding='utf8')):
        o=f['own_ship'];m=f['components']['visible_entities'].get(str(o['uiId']),{}).get('mapPosition') or {}
        if o.get('alive') and m.get('position'):
            poses.append((f['game_clock'],m['position']['x']*arena['widthKm'],(1-m['position']['y'])*arena['heightKm'],math.degrees(m['yaw'])))
    times=[r[0] for r in poses];keys=sorted(measurement['acks'],key=lambda r:r['at'])
    counts=Counter();windows=[];reconstructed={}
    for i,r in enumerate(keys):
        if r['axis']!=axis or (r['seq'],r['key'],r['at']) not in receipts:continue
        counts[axis+'_receipts']+=1
        if any(a['seq']==r['seq'] and a['axis']!=axis for a in keys):continue
        if any(a['ack_s'] is None or a['at']+a['ack_s']>r['at'] for a in keys[:i]):continue
        counts['single_axis_no_prior_pending']+=1
        matches=[v for v in verdicts[r['seq']] if v.get('authorized_axis_keys')==[r['key']] and v['validation_game_clock']<=r['at']]
        if not matches:
            counts['missing_matching_archived_verdict']+=1
            continue
        v=max(matches,key=lambda item:item['validation_game_clock'])
        path=sent_helm_forecast(model,v,[('telegraph' if axis=='gear' else axis,r['expected'],r['at'])],r['at'])
        if not path:
            counts['forecast_rejected']+=1
            continue
        counts['reconstructed']+=1
        reconstructed[i]=path
        held=MotionState(**v['actuation_motion_estimate']);controls=Controls(**v['observed_controls'])
        remaining=r['at']-v['validation_game_clock']
        while remaining>1e-9:
            dt=min(.1,remaining);held=model.advance(held,controls,dt);remaining-=dt
        baseline=[held]
        for _ in range(20):baseline.append(model.advance(baseline[-1],controls,.25))
        for h in (1,3,5):
            t=r['at']+h;j=bisect_left(times,t)
            if j==0 or j>=len(times) or times[j]-times[j-1]>1:continue
            if i+1<len(keys) and keys[i+1]['at']<=times[j]:continue
            a,b=poses[j-1:j+1];u=(t-a[0])/(b[0]-a[0]);p=path['points'][h*4]
            err_m=1000*math.hypot(p['x']-(a[1]+u*(b[1]-a[1])),p['north']-(a[2]+u*(b[2]-a[2])))
            err_h=abs(signed(p['heading']-a[3]-u*signed(b[3]-a[3])))
            old=baseline[h*4]
            held_error=1000*math.hypot(old.x-(a[1]+u*(b[1]-a[1])),old.north-(a[2]+u*(b[2]-a[2])))
            windows.append(dict(seq=r['seq'],axis=axis,key=r['key'],h=h,position_m=err_m,heading_deg=err_h,held_position_m=held_error))
    paired=[]
    by_seq=defaultdict(list)
    for r in keys:by_seq[r['seq']].append(r)
    for seq,pair in by_seq.items():
        if len(pair)!=2 or {r['axis'] for r in pair}!={'gear','rudder'}:continue
        if any((seq,r['key'],r['at']) not in receipts for r in pair):continue
        first,last=pair[0]['at'],pair[-1]['at']
        if any(r['seq']!=seq and r['at']<=last and (r['ack_s'] is None or r['at']+r['ack_s']>first) for r in keys):continue
        names={r['key'] for r in pair}
        matches=[v for v in verdicts[seq] if set(v.get('authorized_axis_keys') or [])==names and v['validation_game_clock']<=first]
        if not matches:continue
        v=max(matches,key=lambda item:item['validation_game_clock'])
        steps=[('telegraph' if r['axis']=='gear' else 'rudder',r['expected'],r['at']) for r in pair]
        paths={label:sent_helm_forecast(model,v,[s for s in steps if label=='both' or s[0]==label],last)
               for label in ('both','telegraph','rudder')}
        if not all(paths.values()):continue
        counts['paired_reconstructed']+=1
        next_time=min((r['at'] for r in keys if r['at']>last),default=math.inf)
        for h in (1,3,5):
            t=last+h;j=bisect_left(times,t)
            if not 0<j<len(times) or times[j]>=next_time or times[j]-times[j-1]>1:continue
            a,b=poses[j-1:j+1];u=(t-a[0])/(b[0]-a[0]);err={}
            for label,path in paths.items():
                p=path['points'][h*4]
                err[label]=[1000*math.hypot(p['x']-a[1]-u*(b[1]-a[1]),p['north']-a[2]-u*(b[2]-a[2])),
                            abs(signed(p['heading']-a[3]-u*signed(b[3]-a[3])))]
            paired.append(dict(seq=seq,h=h,errors=err))
    chained=[]
    for i,new in reconstructed.items():
        if i-1 not in reconstructed:continue
        earlier=keys[i-1];current=keys[i];gap=current['at']-earlier['at']
        if earlier['seq']==current['seq'] or not 0<gap<=2:continue
        old=reconstructed[i-1]
        for h in (1,3):
            t=current['at']+h;j=bisect_left(times,t)
            if not 0<j<len(times) or times[j]-times[j-1]>1 or (i+1<len(keys) and keys[i+1]['at']<=times[j]):continue
            a,b=poses[j-1:j+1];u=(t-a[0])/(b[0]-a[0])
            x=a[1]+u*(b[1]-a[1]);n=a[2]+u*(b[2]-a[2]);heading=a[3]+u*signed(b[3]-a[3])
            tick=min(20.,(gap+h)*4);lo=int(tick);frac=tick-lo
            p,q=old['points'][lo],old['points'][min(20,lo+1)]
            nx=p['x']+frac*(q['x']-p['x']);nn=p['north']+frac*(q['north']-p['north'])
            nh=p['heading']+frac*signed(q['heading']-p['heading']);updated=new['points'][4*h]
            chained.append(dict(first=earlier['seq'],second=current['seq'],gap_s=gap,h=h,
                                reversal=earlier['key']!=current['key'],
                                previous=[1000*math.hypot(nx-x,nn-n),abs(signed(nh-heading))],
                                updated=[1000*math.hypot(updated['x']-x,updated['north']-n),abs(signed(updated['heading']-heading))]))
    reanchors=[]
    for i,r in enumerate(keys):
        ack_seq=r.get('ack_seq')
        if ack_seq is None or ack_seq<=r['seq']+1:continue
        if (r['seq'],r['key'],r['at']) not in receipts:continue
        axis='telegraph' if r['axis']=='gear' else 'rudder'
        for seq in range(r['seq']+1,ack_seq):
            # Use only fresh kinematics here. A rejected proposal can still have a valid observation.
            v=observations.get(seq)
            if not v:continue
            t=v['observed_game_clock'];ctrl=Controls(**v['observed_controls'])
            if t<=r['at'] or getattr(ctrl,axis)!=r['expected']-(1 if r['key'] in ('w','e') else -1):continue
            if i+1<len(keys) and keys[i+1]['at']<=t:continue
            if any(a['at']<=t and (a['ack_s'] is None or a['at']+a['ack_s']>t) for a in keys[:i]):continue
            initial=MotionState(**v['observed_motion'])
            if initial.obstructed:continue
            for horizon in (1,3,5):
                j=bisect_left(times,t+horizon)
                if j==0 or j==len(times) or times[j]-times[j-1]>1:continue
                if i+1<len(keys) and keys[i+1]['at']<=times[j]:continue
                a,b=poses[j-1:j+1];f=(t+horizon-a[0])/(b[0]-a[0])
                x=a[1]+f*(b[1]-a[1]);n=a[2]+f*(b[2]-a[2]);h=a[3]+f*signed(b[3]-a[3])
                results={}
                for label,control in [('observed',ctrl),('pending',replace(ctrl,**{axis:r['expected']}))]:
                    state=initial
                    for _ in range(4*horizon):state=model.advance(state,control,.25)
                    results[label]=[1000*math.hypot(state.x-x,state.north-n),abs(signed(state.heading_deg-h))]
                reanchors.append(dict(receipt_seq=r['seq'],seq=seq,h=horizon,axis=axis,errors=results))
    return dict(capture=capture,counts=counts,windows=windows,paired=paired,chained=chained,reanchors=reanchors)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('measurements',nargs='+',type=Path)
    parser.add_argument('--axis',choices=('rudder','gear'),default='rudder')
    parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    rounds=[audit(json.loads(p.read_bytes()),args.axis) for p in args.measurements];summary={}
    for h in (1,3,5):
        windows=[r for case in rounds for r in case['windows'] if r['h']==h]
        if windows:summary[h]=dict(n=len(windows),**{k:np.percentile([r[k] for r in windows],[50,95]).tolist() for k in ('position_m','heading_deg')})
    args.output.write_text(json.dumps(dict(rounds=rounds,percentiles=[50,95],summary=summary),indent=2))
    print([r['counts'] for r in rounds],summary)
