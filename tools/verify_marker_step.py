"""Retrospective own-motion A/B. Replay key-down clocks, verify each next HUD state."""
import json,sys
from pathlib import Path
from collections import defaultdict,Counter
from dataclasses import replace
from math import hypot,isfinite
from numpy import percentile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.compare_navigation_anchors import load
from wows_autopilot.motion_runtime import load_shared_motion

CASES=['20261211T141337319994Z','20261211T142709286515Z','20261212T074650145254Z','20261212T082141684787Z']
KEYS={'w':('telegraph',1),'s':('telegraph',-1),'q':('rudder',-1),'e':('rudder',1)}


def intervals(start,end,controls,expected,inputs):
    if not 0<end-start<=.8:return None
    touched=set()
    pieces=[]
    for stamp,key in sorted(inputs):
        if not isfinite(stamp) or not start<=stamp<end or key not in KEYS:return None
        axis,step=KEYS[key]
        if axis in touched:return None
        touched.add(axis)
        pieces.append((stamp-start,controls))
        try:
            controls=replace(controls,**{axis:getattr(controls,axis)+step})
        except ValueError:
            # An input at the end of the telegraph/rudder scale cannot prove
            # a one-step transition. Discard this window, not the entire replay.
            return None
        start=stamp
    if controls!=expected:return None
    return pieces+[(end-start,controls)]


def run(folder,model):
    samples={};keys=defaultdict(list);counts=Counter()
    with (folder/'director-training.jsonl').open('rb') as stream:
        for event in map(json.loads,stream):
            if event['kind']=='map_projection_calibration_verified':
                if not event['calibration'].get('verified'):raise ValueError('unverified scale')
            r=event.get('receipt') or {}
            if event['kind']=='scoped_input' and r.get('kind')=='navigation_key' and r.get('input_inserted'):
                keys[r['observed_sequence']].append((r['now_game'],r['key']))
    records=load(folder,model,motion_samples=samples)
    rows=[]
    counts['calibrated_frames']=len(records)
    counts['corrected']=0
    for i,(t,seq,state,controls,_,_) in enumerate(records):
        turn=samples[seq].marker_step_deg
        if turn is None:continue
        counts['corrected']+=1
        baseline=replace(state,heading_deg=(state.heading_deg-turn)%360)
        candidate=state
        changed=0
        pulses=0
        wanted=[1,3,5,10]
        for j in range(i+1,len(records)):
            a,n,_,c,_,_=records[j-1]
            b,m,obs,d,truth,_=records[j]
            pieces=intervals(a,b,c,d,keys[n])
            if m!=n+1 or obs.obstructed or pieces is None:
                counts['interrupted']+=1
                break
            changed+=int(bool(keys[n]))
            pulses+=len(keys[n])
            for dt,order in pieces:
                while dt>1e-9:
                    tick=min(dt,.25)
                    baseline=model.advance(baseline,order,tick)
                    candidate=model.advance(candidate,order,tick)
                    dt-=tick
            if b-t<wanted[0]-.25:continue
            h=wanted.pop(0)
            if abs(b-t-h)<=.25:
                def error(s):return 1000*hypot(s.x-truth[0],s.north-truth[1])
                rows.append(dict(capture=folder.name,sequence=seq,h=h,elapsed=b-t,changes=changed,pulses=pulses,
                                 turn=turn,baseline=error(baseline),candidate=error(candidate)))
            if not wanted:break
    return rows,counts


def summary(rows):
    result={}
    for h in (1,3,5,10):
        for label,minimum in [('all',0),('multiple',2)]:
            g=[r for r in rows if r['h']==h and r['changes']>=minimum]
            if not g:continue
            result[f'{h}s-{label}']=dict(n=len(g),improved=sum(r['candidate']<r['baseline'] for r in g),
                **{k:percentile([r[k] for r in g],[50,95]).round(3).tolist() for k in ('baseline','candidate')})
    return result


if __name__=='__main__':
    out=dict(exclusions={'20261212T080220411406Z':'no verified calibration'},models={},
             metrics='median and p95 displacement in metres, only corrected frames, overlapping windows',
             multiple='inputs on at least two distinct observed frames, parallel keys count once')
    for version in ('v9','v8'):
        model,_=load_shared_motion(ROOT,candidate_path=f'output/controlled-motion-candidate-{version}.json')
        rows=[];cases={}
        for name in CASES:
            group,counts=run(ROOT/'evidence/telemetry/trials'/('asymmetric-battle-'+name),model)
            cases[name]=dict(counts=counts,summary=summary(group))
            rows.extend(group)
        out['models'][version]=dict(cases=cases,summary=summary(rows),rows=rows)
        print(version,summary(rows),flush=True)
    (ROOT/'output/wp-reports/helm-marker-independent.json').write_text(json.dumps(out,indent=2),encoding='utf8')
