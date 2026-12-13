"""Compare unmodified yaw with causal marker-age alignment on identical control logs."""
import argparse,json,sys,math
from pathlib import Path
from dataclasses import replace
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.compare_navigation_anchors import paired,load
from wows_autopilot.motion_runtime import load_shared_motion
from tools.marker_timing import align_heading


def summarize(rows):
    output={}
    for h in (1,3,5,15):
        for label in ('all','turn','changes'):
            groups=[r for r in rows if r['h']==h and
                (label=='all' or (label=='changes' and r['changes']) or (label=='turn' and r['turn']))]
            if not groups:continue
            metrics={'n':len(groups)}
            for key in ('baseline','aligned','lag'):
                v=[r[key] for r in groups if r[key] is not None]
                if not v:continue
                metrics[key]=[round(x,4) for x in np.percentile(v,[50,95])]
            metrics['better']=sum(r['aligned']<r['baseline']-1e-6 for r in groups)
            metrics['worse']=sum(r['aligned']>r['baseline']+1e-6 for r in groups)
            output[str(h)+'_'+label]=metrics
    return output


def compare(folder,model):
    records=load(folder,model)
    ages={};turn={}
    def update(i,s):
        t,seq,_,_,_,marker=records[i]
        samples=[(r[0],(r[2].x,r[2].north)) for r in records[max(0,i-4):i+1]]
        heading,age=align_heading(samples,marker,s.heading_deg,s.yaw_rate_deg_s)
        ages[seq]=age
        turn[seq]=abs(s.yaw_rate_deg_s)>=.5
        return replace(s,heading_deg=heading)
    baseline={(r['seq'],r['h']):r['native_m'] for r in paired(records,model)}
    out=[]
    for row in paired(records,model,initial_adjustment=update):
        seq,h=row['seq'],row['h']
        out.append(dict(h=h,turn=turn[seq],changes=row['changes'],lag=ages[seq],
                        baseline=baseline.pop((seq,h)),aligned=row['native_m']))
    if baseline:raise ValueError('missing paired rows')
    return out


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('folders',nargs='+',type=Path);p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    model,_=load_shared_motion(ROOT,candidate_path='output/controlled-motion-candidate-v9.json')
    sets={'local':[],'vm':[]}
    detail={}
    for folder in args.folders:
        rows=compare(folder,model)
        sets['local' if '20261210T' in folder.name else 'vm'].extend(rows)
        detail[folder.name]=summarize(rows)
    result=dict(scope='Position error in metres, median and p95; lag in seconds. No fit, identical observed controls.',
        groups={k:summarize(v) for k,v in sets.items()},cases=detail)
    args.output.write_text(json.dumps(result,indent=2),encoding='utf8')
    for k,r in result['groups'].items():
        print(k,[(h,v['baseline'],v['aligned']) for h,v in r.items() if h.endswith('_turn')])

