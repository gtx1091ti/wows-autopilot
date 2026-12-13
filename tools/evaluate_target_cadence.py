"""Offline paired, causal forecast checks from archived calibrated game observations."""
import argparse,json,math,sys
from collections import defaultdict
from bisect import bisect_left
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.structured_target_motion import StructuredTargetMotion,displacement, SPEED_SCALE


def read(folder):
    tracks=defaultdict(list)
    with (folder/'director-training.jsonl').open('rb') as source:
        for line in source:
            if b'"kind": "aim"' not in line:continue
            e=json.loads(line)
            if e.get('kind')!='aim':continue
            m=e['motion'];v=e['measurement']
            if v['target_ui_id']!=m['target_id']:raise ValueError('target mismatch')
            stamp=v['observed_game_clock']
            track=tracks[(*m['context'],m['target_id'])]
            if track and stamp<=track[-1]['game_clock']:continue
            point=np.array(v['position_native'])[[0,2]]*.03
            heading=m['heading_radians']
            if track:heading=track[-1]['heading_radians']+(heading-track[-1]['heading_radians']+math.pi)%(2*math.pi)-math.pi
            track.append(dict(game_clock=stamp,position_km=point.tolist(),heading_radians=heading,
                cap=m['speed_cap_km_s'],flight=e['lead']['flight_time_s'],sequence=len(track)+1,
                recorded_kind=m['model_kind'],recorded_span=m['history_span_s'],
                prepared=e['battery_readiness']['minimum_satisfied']))
    return tracks


def slice_history(track,i,span,interval):
    rows=[track[i]]
    for old in reversed(track[:i]):
        dt=rows[-1]['game_clock']-old['game_clock']
        if dt>1.:break
        if dt>=interval-1.e-8:rows.append(old)
        if rows[0]['game_clock']-rows[-1]['game_clock']>=span:break
    return rows[::-1]


def lookup(track,times,t):
    i=bisect_left(times,t)
    if i>=len(times) or i==0 or times[i]-times[i-1]>.35:return None
    a,b=track[i-1],track[i];fraction=(t-times[i-1])/(times[i]-times[i-1])
    return np.array(a['position_km'])*(1-fraction)+np.array(b['position_km'])*fraction


def score(folder):
    samples=[];dt=[];gaps=[];unique=[];runs=0;tracks=read(folder)
    for key,track in tracks.items():
        times=[r['game_clock'] for r in track]
        for a,b in zip(track,track[1:]):
            gap=b['game_clock']-a['game_clock']
            if 0<gap<=1:
                dt.append(gap);unique.append(math.dist(a['position_km'],b['position_km'])>.0001)
            else:gaps.append(gap)
        last=-math.inf
        for i,r in enumerate(track):
            t=times[i]
            if t-last<.24:continue
            last=t
            horizon=r['flight']
            if not .1<=horizon<=15:continue
            truth=lookup(track,times,t+horizon)
            if truth is None:continue
            # Do not bridge loss of visibility or a new sighting at the scoring endpoint.
            if any(times[j]-times[j-1]>1 for j in range(i+1,bisect_left(times,t+horizon)+1)):continue
            truth=truth-np.array(r['position_km'])
            estimator=StructuredTargetMotion(r['cap']/SPEED_SCALE)
            estimator.latest=r;estimator.context=key
            estimates={};metrics={}
            for span in (1.5,2.,2.5,3.,3.5,4.5):
                for interval in (.2,.12):
                    rows=slice_history(track,i,span,interval)
                    if t-rows[0]['game_clock']<span or len(rows)<10:continue
                    try:state=estimator._fit_endpoint(rows)
                    except ValueError:continue
                    offset=np.array(displacement(state,horizon,final=True))
                    name=f'{span:.1f}/{interval:.2f}'
                    estimates[name]=round(float(np.linalg.norm(truth-offset))*1000,3)
                    tt=np.array([row['game_clock']-t for row in rows])
                    xy=np.array([row['position_km'] for row in rows])
                    velocity=np.linalg.lstsq(np.column_stack((np.ones(len(tt)),tt)),xy,rcond=None)[0][1]
                    linear=horizon*velocity
                    estimates['linear_'+name]=round(float(np.linalg.norm(truth-linear))*1000,3)
                    metrics[name]=dict(count=len(rows),turn=abs(math.degrees(state['turn_rate_rad_s'])),
                        fit=state['fit_residual_game_m'],gap=float(np.max(np.diff(tt))),
                        acceleration=abs(state['net_longitudinal_acceleration_km_s2']/SPEED_SCALE),
                        disagreement=1000*float(np.linalg.norm(linear-offset)))
            if estimates:samples.append(dict(capture=folder.name,id=key[-1],at=t,horizon=horizon,errors=estimates,quality=metrics))
    return dict(capture=folder.name,targets=len(tracks),observations=sum(len(t) for t in tracks.values()),
        median_valid_gap_s=float(np.median(dt)),observed_hz=len(dt)/sum(dt),gaps_over_one_second=len(gaps),
        fraction_moved_over_10cm=sum(unique)/len(unique),matchable=len(samples)),samples


def summarize(rows,keys):
    out={}
    for key in keys:
        pairs=[r for r in rows if key in r['errors'] and '4.5/0.20' in r['errors']]
        if not pairs:continue
        def stats(k):
            return [round(float(v),2) for v in np.percentile([r['errors'][k] for r in pairs],[50,95])]
        out[key]=dict(n=len(pairs),subjects=len({(r['capture'],r['id']) for r in pairs}),candidate=stats(key),baseline=stats('4.5/0.20'))
    return out


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('folders',nargs='+',type=Path);ap.add_argument('--output',type=Path,required=True)
    args=ap.parse_args()
    cases=[];data=[]
    for folder in args.folders:
        c,d=score(folder);cases.append(c);data.extend(d);print(c)
    keys=sorted({key for r in data for key in r['errors']})
    result=dict(scope='Game-plane centre displacement error in metres, median/p95 at recorded flight time. Only continuous same-target histories with future calibration. Overlapping samples; not hit rate.',
        cases=cases,paired=summarize(data,keys),windows=data)
    args.output.write_text(json.dumps(result,indent=2,allow_nan=False))
    for key,value in result['paired'].items():print(key,value)

