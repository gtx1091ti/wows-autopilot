"""Score archived upshift predictions against same-vehicle native and minimap displacement."""
import argparse
from bisect import bisect_left
from dataclasses import replace
import json
import math
from pathlib import Path
from statistics import median
from wp14_forecast_audit import ROOT, load_series, predict
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.motion_dynamics import ShipMotionModel


def score(run):
    folder=ROOT/'evidence/telemetry/trials'/run['capture']
    summary=json.loads((folder/'director-training-summary.json').read_bytes())
    identity=summary['motion_model_identity']
    model,bundle=load_shared_motion(folder/'source-snapshot',candidate_path=identity['candidate_path'])
    if bundle['identity']!=identity:raise ValueError('motion identity mismatch')
    path=folder/'director-training.jsonl'
    with path.open(encoding='utf8') as f:
        proof=next((e['calibration'] for l in f if 'map_projection_calibration_verified' in l
                    and (e:=json.loads(l)).get('kind')=='map_projection_calibration_verified'
                    and e['calibration'].get('verified') and e['calibration'].get('capture_id')==folder.name),None)
    if not proof:return [],'missing verified calibration'
    native={}
    with (folder/'director-frames.jsonl').open(encoding='utf8') as f:
        for l in f:
            frame=json.loads(l);own=frame.get('own_ship') or {};p=own.get('position') or {}
            if ([frame['session'],frame['battle_serial']]==proof['context'] and own.get('uiId')==proof['own_ui_id']
                    and own.get('alive') and all(isinstance(p.get(k),(int,float)) and math.isfinite(p[k]) for k in ('x','z'))):
                native[frame['game_clock']]=(p['x'],p['z'])
    alternative=ShipMotionModel(replace(model.parameters,propulsion=replace(model.parameters.propulsion,
        spool_forward=run['spool_equipment_s'])),model.kinematics)
    series=load_series(path);times=[r[0] for r in series];rows=[]
    for row in run['rows']:
        i=bisect_left(times,row['start']);j=bisect_left(times,row['start']+row['horizon']-.26)
        if times[i]!=row['start'] or times[i] not in native or times[j] not in native:continue
        measured=[(b-a)*proof['native_unit_km'] for a,b in zip(native[times[i]],native[times[j]])]
        initial=series[i][1];results={}
        for name,m in [('recorded_model',model),('equipment_spool',alternative)]:
            end,_=predict(m,series,i,times[j]);delta=[end.x-initial.x,end.north-initial.north]
            results[name]=1000*math.dist(delta,measured)
        rows.append(dict(clock=times[i],horizon=row['horizon'],native=results,
                         minimap={k:row['errors'][k]['position_error_m'] for k in results}))
    return rows,None


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('input',type=Path);ap.add_argument('output',type=Path)
    a=ap.parse_args();cases={};missing={}
    for run in json.loads(a.input.read_bytes())['rounds']:
        cases[run['capture']],reason=score(run)
        if reason:missing[run['capture']]=reason
    summary={}
    for h in (5,10):
        rows=[r for group in cases.values() for r in group if r['horizon']==h]
        for source in ('minimap','native'):
            v=[r[source] for r in rows]
            if v:summary[f'{h}s/{source}']=dict(n=len(v),baseline_m=median(x['recorded_model'] for x in v),
                equipment_m=median(x['equipment_spool'] for x in v),improved=sum(x['equipment_spool']<x['recorded_model'] for x in v))
    a.output.write_text(json.dumps(dict(summary=summary,unavailable=missing,cases=cases),indent=2))
    print(summary,missing)
