"""Closed-loop C1 acceptance grids for the degraded robust stage (synthetic actuators only).

(a) upstream: >=5 km normal approach into each surveyed site; (b) shoreward: 2/3/4 gear x 0/20/40/55 deg.
Each case: 27 spawn perturbations (nominal + 26), ACK 2.0 s (default) or as given.
"""
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse,gzip,json,os,subprocess,sys
STAGE=Path(__file__).resolve().parents[1];ROOT=STAGE
SITES=('channel-shards','channel-tierra','s1','s2','s3','s4','ice')
NORMAL={'clear','alternative_checked','single_curve','existing_veto'}

def summarize(r):
    rows=r['trace'];changes=[];direction=0;bad=[];fast_reverse=[];cmp=dict(normal=0,identical=0,relief=0,other=[])
    for row in rows:
        gear=row['applied_gear']
        if gear:
            sign=1 if gear>0 else -1
            if direction and sign!=direction:changes.append(row['t'])
            direction=sign
        guard=row['navigation_guard'] or {}
        if guard.get('reason')=='follow_clear_public_route' and row['desired']['telegraph']<0 and row.get('selection_reason') not in ('close_quarters_reverse','degraded_stall_escape'):
            bad.append(row['sequence'])
        if row['desired']['telegraph']<0 and row['applied_gear']>0 and max(abs(row['speed']),abs(row['estimated_knots'] or 0))>17:
            fast_reverse.append(row['t'])
        c=row.get('safety_comparison')
        if c and c['reference']['state'] in NORMAL:
            cmp['normal']+=1
            if c['reference']==c['candidate']:cmp['identical']+=1
            elif c['reference']['state']=='existing_veto' and c['candidate']['state'] in ('clear','alternative_checked'):cmp['relief']+=1
            else:cmp['other'].append([row['t'],c])
    deg=[v for v in rows if v['state'] in ('buffer_degraded','collision_predicted')]
    timing=[v['degraded_timing']['selection_ms'] for v in rows if v.get('degraded_timing')]
    py=[v['degraded_audit']['py_ms'] for v in rows if v.get('degraded_audit')]
    return dict(reason=r['reason'],time_s=rows[-1]['t'] if rows else None,
        source_contact=(r.get('minimum_source_sweep_km') is not None and r['minimum_source_sweep_km']<=0) or r['reason']=='source_clearance_unconfirmed',
        min_source_gap_km=r.get('minimum_source_sweep_km'),first_interpolated_field_zero_s=r.get('first_interpolated_field_zero_s'),
        collision_predicted=any(v['state']=='collision_predicted' for v in rows),
        degraded_frames=len(deg),min_degraded_km=min((v['worst_branch_km'] for v in deg if v['worst_branch_km'] is not None),default=None),
        unlabelled_reverse=bad,fast_reverse_requests=fast_reverse,
        max_reversals_10s=max((sum(t-10<s<=t for s in changes) for t in changes),default=0),
        js_selection_ms=sorted(timing)[-1] if timing else None,py_verify_ms=sorted(py)[-1] if py else None,
        js_ms_all=timing,py_ms_all=py,
        disagreements=sum(bool(v.get('geometry_disagreement')) for v in rows),
        timeouts=sum((v.get('degraded_timing') or {}).get('timeouts',0) for v in rows),
        unsteered_contact_s=r.get('unsteered_contact_s'),first_intervention_s=r.get('first_platform_intervention_s'),
        intervention=r.get('intervention'),first_state=rows[0]['state'] if rows else None,
        comparison=cmp,failure=r.get('failure'))

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--mode',choices=('upstream','shoreward'),required=True)
    ap.add_argument('--nominal-only',action='store_true');ap.add_argument('--workers',type=int,default=12)
    ap.add_argument('--delay',type=float,default=2.);ap.add_argument('--sites',nargs='*',default=list(SITES))
    ap.add_argument('--tag',default='')
    a=ap.parse_args()
    out=ROOT/'output/wp-reports/C1-degraded-robust-grid'/(a.mode+a.tag);out.mkdir(parents=True,exist_ok=True)
    origins=[(0,0,0)]
    if not a.nominal_only:origins+= [p for p in product((-.05,0,.05),(-.05,0,.05),(-1,0,1)) if any(p)]
    angles=(0,) if a.mode=='upstream' else (0,20,40,55)
    env=dict(os.environ,WOWS_COMPARE_SAFETY=str(ROOT/'output/wp-plans/C1-field-degraded-certified/wows_autopilot/platform_safety.js'))
    def run(case):
        origin,site,gear,angle=case
        name=f"{site}-g{gear}-a{angle}-"+'_'.join(map(str,origin));summary=out/(name+'.json')
        if summary.exists():return
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'r.json'
            cmd=[sys.executable,str(STAGE/'tools/probe_field_high_speed.py'),'--site',site,'--gear',str(gear),'--angle',str(angle),
                 '--delay',str(a.delay),'--origin',*map(str,origin),'--output',str(path)]+(['--upstream'] if a.mode=='upstream' else [])
            proc=subprocess.run(cmd,cwd=ROOT,capture_output=True,timeout=900,env=env)
            if proc.returncode or not path.exists():
                summary.write_text(json.dumps(dict(site=site,gear=gear,angle=angle,origin=origin,reason='runner_error',stderr=proc.stderr.decode()[-2000:])));return
            raw=path.read_bytes();r=json.loads(raw);s=summarize(r)
            s.update(site=site,gear=gear,angle=angle,origin=origin,delay=a.delay)
            if s['source_contact'] or s['collision_predicted'] or s['reason'] not in ('goal_reached','horizon') or s['comparison']['other']:
                (out/(name+'.trace.json.gz')).write_bytes(gzip.compress(raw,compresslevel=3,mtime=0))
            summary.write_text(json.dumps(s))
    cases=list(product(origins,a.sites,(2,3,4),angles))
    with ThreadPoolExecutor(max_workers=a.workers) as pool:list(pool.map(run,cases))
    print('done',len(cases))
if __name__=='__main__':main()
