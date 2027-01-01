"""Read-only comparison with the complete development tables and recorded battle observations."""
import argparse
from collections import Counter
from dataclasses import replace
import json
from math import sin,cos,radians,atan2,degrees
from pathlib import Path
from statistics import median
import sys
from time import perf_counter_ns
from tempfile import TemporaryDirectory

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot import aim_policies,plate_views
from wows_autopilot.client_data import catalogue,task,roster,profile
from wows_autopilot.fixed_aim import select_region
from wows_autopilot.fixed_ammo import sap_pair,observed_round
from wows_autopilot.fleet_motion import bind_motion_profile
from wows_autopilot.section_evidence import FRESH,STRUCTURE_REDUCED


def read(path):
    return json.loads(path.read_bytes())


def check(condition,detail):
    if not condition:
        raise AssertionError(detail)


def compare_cells(entry):
    """Compare each distance, bearing, section state and dispersion, not just the winning point."""
    book=aim_policies.manifest(entry.root)
    ref=aim_policies.manifest(ROOT)
    verified=0
    for pid,key in book['targets'].items():
        check(ref['targets'][pid]==key,('different hull',pid))
        small=aim_policies._read(entry.root,key)
        large=aim_policies._read(ROOT,key)
        for shell in entry.rounds:
            a,b=[aim_policies._binding(home,shell) for home in (entry.root,ROOT)]
            check(a and b and a['km']==b['km'],('different grid',pid,shell.ammo))
            cols=len(a['km'])
            kind=int(shell.kind=='CS')
            left=small[kind][...,a['start']:a['start']+cols]
            right=large[kind][...,b['start']:b['start']+cols]
            check(np.array_equal(left,right),('changed policy',pid,shell.ammo))
            verified+=left.size
        for token in plate_views.manifest(entry.root)['ships'][pid]['variants'].values():
            ours=plate_views.manifest(entry.root)['planes'][token]
            original=plate_views.manifest(ROOT)['planes'][token]
            check(ours['sha256']==original['sha256'],'changed armor')
            check(np.array_equal(plate_views.panel_grid(entry.root,token)[0],
                                 plate_views.panel_grid(ROOT,token)[0]),'changed panels')
    return verified


def timing(values):
    return dict(samples=len(values),median_us=round(median(values),2),
                p95_us=round(float(np.quantile(values,.95)),2),
                p99_us=round(float(np.quantile(values,.99)),2))


def evaluate(entry, samples, repeat):
    decisions=[]
    methods=Counter()
    times={key:[] for key in ('reference','local')}
    homes={'reference':ROOT,'local':entry.root}
    for idx in range(repeat+1):
        results={}
        # Alternate order, keeping a cold pass out of the steady-state timed samples.
        for key in (('reference','local') if idx%2==0 else ('local','reference')):
            row=[]
            for shot,kind,pose,pid,factors in samples:
                start=perf_counter_ns()
                decision=select_region(shot,kind,pose,entry.dimensions[pid],root=homes[key],factors=factors)
                elapsed=perf_counter_ns()-start
                check(decision and decision.get('weapon_release_authorized') is False,('no advisory',key,pid))
                row.append(tuple(decision.get(k) for k in ('selected_part','anchor_m','mode_choice',
                            'section_factors','penetration_mm','weapon_release_authorized','armor_angle_checked')))
                if idx:times[key].append(elapsed/1000)
                elif key=='local':methods[decision['source']]+=1
            results[key]=row
        check(results['reference']==results['local'],'changed aim advice')
        if not idx:decisions=results['local']
    return dict(parameter=entry.owner,decisions=len(decisions),methods=dict(methods),
                signature=catalogue.digest(catalogue.encoded(decisions)),
                timing={k:timing(v) for k,v in times.items()})


def samples(path,rounds):
    with path.open('rb') as frames:
        for line in frames:
            if b'shot_input' not in line[:128]:continue
            event=json.loads(line)
            if event['kind']!='shot_input':continue
            rec=event.get('impact_selection') or {}
            if rec.get('method')!='fixed_penetration_area':continue
            shot=next(s for s in rounds if s.ammo==event['ammo_id'])
            yield (shot,rec['target_kind'],rec['impact_pose'],rec['target_parameter_id'],
                   tuple(rec.get('section_factors') or FRESH))


def sap_matrix(dual,rows):
    for pid,row in rows.items():
        for angle in (0,35,58,80,90,148,180,230,270,310):
            a=radians(angle)
            for km in (3.,8.3,12.):
                pose=dict(aspect_degrees=degrees(atan2(abs(sin(a)),abs(cos(a)))),
                          exposed_end='bow' if cos(a)>=0 else 'stern',flight_time_s=.65*km,
                          incoming_local_xz=(-sin(a)*km,-cos(a)*km),range_km=km)
                for shell in dual.rounds:
                    for section in (FRESH,STRUCTURE_REDUCED):
                        yield shell,row['kind'],pose,pid,section


def verify(game,installation,frames,alternate,repeat):
    binding=profile.read_profile(installation,required=True)
    check(binding['build']==profile.SCHEMA_BUILD,'reference oracle is for calibration build only')
    client=catalogue.InstalledBuild(game,binding['build'])
    db=catalogue.Catalogue(profile.local_path(installation,'registry.sqlite'))
    comparisons=[]
    total=0
    with TemporaryDirectory() as directory,task.Task(db,client,directory,revision=binding) as job:
        for source in frames:
            frame=read(source)
            plan=read(source.with_name('asymmetric-bound-plan.json'))
            match,rounds=roster.fitted_rounds(frame,plan)
            entry=job.warm(match,rounds)
            total+=compare_cells(entry)
            observed=list(samples(source.with_name('director-training.jsonl'),rounds))
            check(observed,'no recorded fixed penetration decisions')
            comparisons.append(evaluate(entry,observed,repeat))
            check(job.warm(match,rounds).stats['built']==0,'failed to reuse within a task')
        # Use the real training ammunition with a controlled target matrix.
        # Training is not evidence of live duty eligibility.
        with alternate.open('rb') as f:
            frame=json.loads(f.readline())
        actual=observed_round(frame,bind_motion_profile(frame)['armament'])
        check(actual and actual.kind=='CS','expected real SAP training load')
        pair=sap_pair(actual.ship)
        factor=actual.spread/pair[int(actual.alternate)].spread
        pair=tuple(replace(s,range_km=actual.range_km,spread=s.spread*factor) for s in pair)
        ids=(4179539376,4074714928,4276041424,4179539792)
        dual=job.warm(replace(match,serial=match.serial+1,own=actual.ship,enemies=ids),pair)
        total+=compare_cells(dual)
        comparisons.append(evaluate(dual,list(sap_matrix(dual,db.rows(binding['stamp'],ids))),repeat))
    check(not job.path.exists() and not job.blocks and not job.recipes,'duty cache retained')
    return dict(grid_bytes=total,comparisons=comparisons,preparations=job.receipts)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--game',required=True,type=Path)
    parser.add_argument('--installation',required=True,type=Path)
    parser.add_argument('--alternate',required=True,type=Path)
    parser.add_argument('--frames',required=True,type=Path,nargs='+')
    parser.add_argument('--repeat',type=int,default=8)
    args=parser.parse_args()
    print(json.dumps(verify(args.game,args.installation,args.frames,args.alternate,args.repeat),indent=2))
