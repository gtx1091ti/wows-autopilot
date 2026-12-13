"""Offline own-heading and yaw ablation; same controls in each prediction."""
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
import gzip,json,math,sys,argparse
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.compare_navigation_anchors import load,paired
from wows_autopilot.motion_runtime import load_shared_motion
from tools.marker_timing import marker_age
from wows_autopilot.control_rollout import MotionState,Controls
from dataclasses import asdict

BASE=ROOT/'output/wp-reports'
here=BASE/'helm-release-records.json.gz'
key='asymmetric-battle-20261212T100137888197Z'


def export(model):
    folders=[*json.loads((BASE/'VM-heading-age.json').read_bytes())['cases'],
             'asymmetric-battle-20261212T082141684787Z',key]
    with gzip.open(here,'wt') as f:
        for name in dict.fromkeys(folders):
            rows=load(ROOT/'evidence/telemetry/trials'/name,model)
            f.write(json.dumps([name,[(t,seq,asdict(s),asdict(c),point,m) for t,seq,s,c,point,m in rows]])+'\n')
            print(name,len(rows),flush=True)


def records():
    with gzip.open(here,'rt') as f:
        for line in f:
            name,rr=json.loads(line)
            yield name,[(t,n,MotionState(**s),Controls(**c),p,m) for t,n,s,c,p,m in rr]


def diff(a,b):
    return (a-b+180)%360-180


def natural(rows,i):
    t,seq,s,c,point,m=rows[i]
    samples=rows[max(0,i-4):i+1]
    h=s.heading_deg
    yaw=s.yaw_rate_deg_s
    if len(samples)<4 or s.speed_knots<5 or s.obstructed or any(
        not 0<r[0]-l[0]<=.8 or l[2].speed_knots<3 for l,r in zip(samples,samples[1:])):
        return h,yaw
    courses=[]
    for a,b in zip(samples,samples[1:]):
        x=b[4][0]-a[4][0];n=b[4][1]-a[4][1]
        if math.hypot(x,n)<.005:return h,yaw
        course=math.degrees(math.atan2(x,n))
        slip=(a[2].course_slip_deg+b[2].course_slip_deg)*.5
        courses.append(((a[0]+b[0])/2, diff(course+slip,h)))
    d=(courses[-1][1]-courses[0][1])/(courses[-1][0]-courses[0][0])
    offset=courses[-1][1]+d*(t-courses[-1][0])
    if abs(offset)>5 or abs(d)>8:return h,yaw
    return (h+offset)%360,d


def compare(name,rr,model,variants):
    summary=[]
    alt=[natural(rr,i) for i in range(len(rr))]
    groups={}
    for method in variants:
        def adjust(i,s):
            h,yaw=alt[i]
            if method=='base':return s
            if method=='heading':return replace(s,heading_deg=h)
            if method=='yaw':return replace(s,yaw_rate_deg_s=yaw)
            if method=='both':return replace(s,heading_deg=h,yaw_rate_deg_s=yaw)
            if method.startswith('repeat'):
                if i<1 or abs(diff(s.heading_deg,rr[i-1][2].heading_deg))>1e-6:return s
                if method=='repeat_yaw':return replace(s,yaw_rate_deg_s=yaw)
                if method=='repeat_half':return replace(s,heading_deg=(s.heading_deg+.5*diff(h,s.heading_deg))%360,
                                                        yaw_rate_deg_s=.5*(yaw+s.yaw_rate_deg_s))
                if method=='repeat_both':return replace(s,heading_deg=h,yaw_rate_deg_s=yaw)
                if method=='repeat_shift':return replace(s,heading_deg=(s.heading_deg+.5*diff(h,s.heading_deg))%360,
                                                         yaw_rate_deg_s=yaw)
            if method=='mix':
                return replace(s,heading_deg=(s.heading_deg+.5*diff(h,s.heading_deg))%360,
                               yaw_rate_deg_s=(yaw+s.yaw_rate_deg_s)*.5)
            raise ValueError(method)
        for r in paired(rr,model,initial_adjustment=adjust):
            key=(r['seq'],r['h'])
            if key not in groups:
                groups[key]=dict(name=name,seq=r['seq'],h=r['h'],changed=bool(r['changes']))
            groups[key][method]=r['native_m']
    return list(groups.values())


def summarize(rows,variants):
    result={}
    for k in (1,3,5,15):
        part=[r for r in rows if r['h']==k]
        if not part:continue
        result[k]=dict(n=len(part),**{m:np.percentile([r[m] for r in part],[50,95]).round(3).tolist() for m in variants})
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--export',action='store_true')
    p.add_argument('--cases',default='all')
    args=p.parse_args()
    model,_=load_shared_motion(ROOT,candidate_path='output/controlled-motion-candidate-v9.json')
    if args.export:
        from unittest.mock import patch
        with patch('wows_autopilot.motion_observer.align_repeated_marker',lambda samples,state:state):
            export(model)
    variants=['base','repeat_yaw','repeat_half','repeat_both','repeat_shift']
    allrows=[]
    for name,rr in records():
        if args.cases!='all' and args.cases not in name:continue
        allrows.extend(compare(name,rr,model,variants))
    report={}
    for label,rows in [('local',[r for r in allrows if '20261210' in r['name']]),
                       ('vm',[r for r in allrows if '20261212' in r['name']]),
                       ('latest',[r for r in allrows if key==r['name']])]:
        report[label]=summarize(rows,variants)
        if rows:print(label,report[label],flush=True)
    (BASE/('helm-release-stale-'+args.cases+'.json')).write_text(json.dumps(report,indent=2))

