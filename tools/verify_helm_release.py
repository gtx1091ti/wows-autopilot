"""Compare the shipped motion observer with the same estimator minus marker correction."""
from pathlib import Path
import json,sys

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.compare_navigation_anchors import load,paired
from tools.study_helm_release import records,BASE
from wows_autopilot.motion_runtime import load_shared_motion


def compare(folder,model,old):
    new=load(folder,model)
    if len(new)!=len(old):raise ValueError('different number of steps')
    changed=set()
    for a,b in zip(old,new):
        if (a[0],a[1],a[3],tuple(a[4]))!=(b[0],b[1],b[3],tuple(b[4])):
            raise ValueError('mismatched clock, sequence, controls or native reference')
        if a[2].heading_deg!=b[2].heading_deg or a[2].yaw_rate_deg_s!=b[2].yaw_rate_deg_s:
            changed.add(a[1])
    before={(r['seq'],r['h']):r for r in paired(old,model)}
    out=[]
    for r in paired(new,model):
        orig=before.pop((r['seq'],r['h']))
        if orig['changes']!=r['changes']:raise ValueError('changed controls')
        out.append(dict(capture=folder.name,seq=r['seq'],h=r['h'],changes=r['changes'],
                        adjusted=r['seq'] in changed,old=orig['native_m'],new=r['native_m']))
    if before:raise ValueError('missing observations')
    return out,len(changed)


def describe(rows):
    result={}
    for h in [1,3,5,15]:
        g=[r for r in rows if r['h']==h]
        if not g:continue
        result[h]=dict(n=len(g),affected=sum(r['adjusted'] for r in g),
            improved=sum(r['new']<r['old']-1e-6 for r in g),
            worse=sum(r['new']>r['old']+1e-6 for r in g),
            **{k:np.percentile([r[k] for r in g],[50,95]).round(4).tolist() for k in ('old','new')})
    return result


def main():
    model,_=load_shared_motion(ROOT,candidate_path='output/controlled-motion-candidate-v9.json')
    cases={}
    rows=[]
    for name,old in records():
        folder=ROOT/'evidence/telemetry/trials'/name
        result,n=compare(folder,model,old)
        cases[name]=dict(changed=n,frames=len(old),summary=describe(result))
        rows.extend(result)
    groups={}
    for site in ('20261210','20261212'):
        group=[r for r in rows if site in r['capture']]
        for kind,values in [('all',group),('changed_controls',[r for r in group if r['changes']]),
                            ('adjusted',[r for r in group if r['adjusted']])]:
            groups[site+'_'+kind]=describe(values)
    out=dict(scope='Observed post-calibration controls and native endpoints, overlapping windows, metres.',
             cases=cases,groups=groups)
    (BASE/'helm-release-verification.json').write_text(json.dumps(out,indent=2))
    print(groups['20261212_all'])


if __name__=='__main__':main()
