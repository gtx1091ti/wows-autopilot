"""Verify replay engine direction/level against the observed own telegraph on independent matched clocks."""
import argparse
import json
import struct
from collections import Counter,defaultdict
from pathlib import Path
import numpy as np
from audit_replay_motion import ROOT,packets,read_archive
from analyze_secondary_convergence import read


def compare(folder,replay,schema):
    hdr,_,stream,digest=read_archive(replay)
    if hdr[0]['clientVersionFromExe'].split(',')[-1]!='13699633':raise ValueError('build mismatch')
    owned,={struct.unpack('<I',payload)[0] for k,t,payload in packets(stream) if k==32 and len(payload)==4}
    pid,=[v['shipId'] for v in hdr[0]['vehicles'] if v['relation']==0]
    poses={};changes=defaultdict(list)
    for k,t,b in packets(stream):
        if k==44 and len(b)==32:
            uid,parent,x,_,z,*_=struct.unpack('<II6f',b)
            if uid==owned and parent==0:poses[t]=(x,z)
        if k==7 and len(b)==13:
            uid,prop,length=struct.unpack_from('<III',b)
            field,ty=schema.get(str(prop),('',''))
            if uid==owned and length==1 and (field,ty) in [('enginePower','UINT8'),('engineDir','INT8')]:
                changes[field].append((t,struct.unpack_from('<B' if ty=='UINT8' else '<b',b,12)[0]))
    samples=[]
    for f in read(folder/'director-frames.jsonl'):
        o=f['own_ship'];entity=f['components']['visible_entities'].get(str(o['uiId']),{})
        if not o.get('alive') or not o.get('position'):continue
        if entity['vehicle']['id']!=owned or o['parameter_binding']['parameter_id']!=pid:raise ValueError('own vehicle mismatch')
        telegraph=[v['data']['state'] for v in f['components']['global']['cruise'] if v['data'].get('type')==0]
        if len(telegraph)==1:samples.append((f['game_clock'],o['position']['x'],o['position']['z'],telegraph[0]))
    times=np.array(sorted(poses));xy=np.array([poses[t] for t in times]);s=np.asarray(samples);a,b=np.array_split(s,2)
    def residual(offset,part):
        t=part[:,0]+offset
        if min(t)<times[0] or max(t)>times[-1]:return np.full(len(t),np.inf)
        return np.hypot(np.interp(t,times,xy[:,0])-part[:,1],np.interp(t,times,xy[:,1])-part[:,2])*30
    guess=times[0]-s[0,0]
    loss=lambda offset:np.median(residual(offset,a))
    coarse=min((guess+i for i in range(-20,121)),key=loss)
    offset=min((coarse+i/100 for i in range(-100,101)),key=loss)
    p95=float(np.percentile(residual(offset,b),95))
    result=dict(capture=folder.name,replay=replay.name,sha256=digest,vehicle_id=owned,offset=offset,validation_p95_m=p95)
    if not np.isfinite(p95) or p95>5: return result,[]
    states={}
    for field in ('engineDir','enginePower'):
        values=np.asarray(sorted(changes[field]))
        if not values.size:return result,[]
        indices=np.searchsorted(values[:,0],s[:,0]+offset,side='right')-1
        states[field]=[int(values[i,1]) if i>=0 else None for i in indices]
    rows=[((direction,level),int(gear)) for direction,level,gear in zip(states['engineDir'],states['enginePower'],s[:,3])
          if direction is not None and level is not None]
    result['matched']=len(rows)
    return result,rows


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--pair',nargs=2,action='append',required=True,metavar=('TRIAL','REPLAY'))
    ap.add_argument('--output',type=Path,required=True)
    args=ap.parse_args()
    schema=json.loads((ROOT/'sandbox/references/motion-research/schema-audit/field-index.json').read_bytes())
    reports=[];all_rows=[]
    for trial,replay in args.pair:
        report,rows=compare(Path(trial),Path(replay),schema)
        reports.append(report);all_rows.append(rows)
    counts=defaultdict(Counter)
    for case in all_rows[:-1]:
        for state,gear in case:counts[state][gear]+=1
    lookup={state:c.most_common(1)[0][0] for state,c in counts.items()}
    test=all_rows[-1]
    result=dict(cases=reports,training_states={str(state):dict(c) for state,c in counts.items()},
                holdout_n=len(test),unseen_states=sum(s not in lookup for s,g in test),
                correct=sum(lookup.get(s)==g for s,g in test),always_full_ahead=sum(g==4 for _,g in test),
                scope='First half of each encounter calibrates clock; second half independently verifies it. Last encounter is held out for engine-level lookup.')
    args.output.write_text(json.dumps(result,indent=2),encoding='utf8')
    print([(r['capture'],round(r['validation_p95_m'],2),r.get('matched',0)) for r in reports],len(test),result['correct'],result['always_full_ahead'])
