"""Replay upstream game navigation with synthetic actuators and retain compressed frame histories."""
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import gzip
import hashlib
import json
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
STAGE=ROOT/'output/wp-plans/C1-field-transit-cost'
SITES=('channel-shards','channel-tierra','s1','s2','s3','s4','ice')

def fingerprint():
    digest=hashlib.sha256()
    paths=[*STAGE.glob('wows_autopilot/*.js'),*STAGE.glob('wows_autopilot/*.py'),
           *STAGE.glob('tools/*.cjs'),ROOT/'tools/probe_field_high_speed.py',ROOT/'tools/alpha_hull_oracle.py']
    for path in sorted(paths):
        digest.update(path.relative_to(ROOT).as_posix().encode()+b'\0'+path.read_bytes())
    return digest.hexdigest()

def summarize(r):
    rows=r['trace'];changes=[];direction=0;episodes=[];bad=[]
    for row in rows:
        gear=row['applied_gear']
        if gear:
            sign=1 if gear>0 else -1
            if direction and sign!=direction:changes.append(row['t'])
            direction=sign
        if row.get('reverse_episode'):episodes.append([row['sequence'],row['reverse_episode']])
        guard=row['navigation_guard'] or {}
        if guard.get('reason')=='follow_clear_public_route' and row['desired']['telegraph']<0 and row.get('selection_reason')!='close_quarters_reverse':
            bad.append(row['sequence'])
    return dict(reason=r['reason'],time_s=rows[-1]['t'] if rows else None,unlabelled_reverse=bad,reverse_episodes=episodes,
                max_reversals_10s=max((sum(t-10<s<=t for s in changes) for t in changes),default=0),
                reversals_s=changes,min_source_gap_km=min((v['source_sweep_lower_km'] for v in rows),default=None),
                min_degraded_km=min((v['worst_branch_km'] for v in rows if v['state']=='buffer_degraded'),default=None),
                collision_predicted=any(v['state']=='collision_predicted' for v in rows),
                sources=sorted({v['source']['source'] for v in rows}),failure=r.get('failure'))

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--nominal-only',action='store_true')
    parser.add_argument('--workers',type=int,default=2)
    args=parser.parse_args()
    build=fingerprint();out=ROOT/'output/wp-reports/C1-upstream-normal'/build
    out.mkdir(parents=True,exist_ok=True)
    origins=[(0,0,0)]
    if not args.nominal_only:origins.extend(p for p in product((-.05,0,.05),(-.05,0,.05),(-1,0,1)) if any(p))
    def run(case):
        origin,site,gear=case
        name=f"{site}-g{gear}-"+'_'.join(map(str,origin));summary=out/(name+'.json')
        archive=out/(name+'.json.gz')
        if summary.exists() and archive.exists():return
        if fingerprint()!=build:raise RuntimeError('staged dependency changed; current batch stopped')
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'result.json'
            command=[sys.executable,str(ROOT/'tools/probe_field_high_speed.py'),'--transit-cost','--upstream',
                     '--site',site,'--gear',str(gear),'--angle','0','--origin',*map(str,origin),'--output',str(path)]
            subprocess.run(command,cwd=ROOT,check=True,capture_output=True,timeout=180)
            raw=path.read_bytes();record=json.loads(raw);s=summarize(record)
            if fingerprint()!=build:raise RuntimeError('staged dependency changed during run')
            zipped=archive.with_suffix('.gz.tmp');zipped.write_bytes(gzip.compress(raw,compresslevel=3,mtime=0));zipped.replace(archive)
            s.update(build=build,site=site,gear=gear,origin=origin,trace_sha256=hashlib.sha256(raw).hexdigest())
            temp=summary.with_suffix('.json.tmp');temp.write_text(json.dumps(s));temp.replace(summary)
            if not any(origin) or s['reason']!='goal_reached':print(name,s['reason'],s['max_reversals_10s'],flush=True)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for _ in pool.map(run,product(origins,SITES,(2,3,4))):pass

if __name__=='__main__':main()
