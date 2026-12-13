"""Offline motion predictions from compact sandbox samples or original telemetry."""
import argparse
from collections import defaultdict, namedtuple
from dataclasses import replace
import json
from math import hypot
from unittest.mock import patch
from pathlib import Path
import numpy as np

from tools.audit_motion_timing import ROOT, advance, intervals, load_shared_motion, replay
from wows_autopilot.control_rollout import MotionState, Controls
from wows_autopilot.sampled_speed import estimate, trace_rows, blend_speed, spool_adjustment
from wows_autopilot.sandbox_replay_codec import iter_frames


CompactMotion = namedtuple('CompactMotion', (
    'clock sequence raw controls position packet unit hud blended spool_delta '
    'residual_delta warning marker_step jammed_axes'
))


def from_compact(path, model):
    data = {}
    seen = set()
    keys = defaultdict(list)
    capture = None
    for frame in iter_frames(path, with_tracks=False):
        if capture is None:
            capture = frame['capture_id']
        if frame['capture_id'] != capture:
            raise ValueError('mixed captures')
        if frame.get('input_handoff'):
            break
        for op in frame.get('operations') or ():
            if op.get('kind') == 'navigation_key' and op.get('input_inserted'):
                k = (op['observed_sequence'], op['now_game'], op['key'])
                if k not in seen:
                    keys[k[0]].append(k[1:])
                    seen.add(k)
        seed = frame.get('motion_seed')
        ref = frame.get('motion_observation') or {}
        if not seed or not ref.get('native_xz'):
            continue
        n, t = frame['source_frame'], frame['game_clock']
        if (n != seed['sequence'] or t != seed['clock'] or
                seed['profile_sha256'] != model.identity['candidate_sha256']):
            raise ValueError('seed identity mismatch')
        unit = ref['native_unit_km']
        pos = tuple(v*unit for v in ref['native_xz'])
        actual = MotionState(**seed['initial'])
        base = replace(actual, engine_power=actual.engine_power-seed.get('sampled_power_delta',0)-seed.get('residual_power_delta',0))
        start = replace(base, speed_knots=actual.speed_knots-seed.get('sampled_speed_delta',0))
        data[n] = CompactMotion(t, n, start, Controls(**seed['controls']), pos,
                   frame.get('own_motion_samples'), unit, frame['observed']['speed_knots'],
                   base if 'sampled_speed_delta' in seed else None,
                   seed.get('sampled_power_delta'), seed.get('residual_power_delta'),
                   frame.get('collision_warning_level'), seed.get('marker_step_deg'), seed.get('jammed_axes'))
    if not data:
        raise ValueError('no bound motion seeds')
    return [data[k] for k in sorted(data)],keys


def from_raw(folder, model):
    keys = defaultdict(list)
    with (folder/'director-training.jsonl').open('rb') as f:
        for line in f:
            if b'navigation_key' not in line:
                continue
            event = json.loads(line)
            op = event.get('receipt') or {}
            if event['kind']=='scoped_input' and op.get('kind')=='navigation_key' and op.get('input_inserted'):
                keys[op['observed_sequence']].append((op['now_game'],op['key']))
    extra = {}
    with (folder/'director-frames.jsonl').open('rb') as f:
        for line in f:
            r = json.loads(line)
            hud = next((v['data']['value'] for v in r['components']['global']['cruise']
                        if v['data']['type']==0),None)
            extra[r['sequence']] = (r.get('own_motion_samples'),r['world_units']['native_unit_meters']/1000,hud)
    with patch('wows_autopilot.world_state.trace_rows', return_value=()):
        original = replay.load(folder,model,motion_samples={},displacement_only=True)
    return [(*row[:5],*extra[row[1]]) for row in original],keys


def windows(records, keys, model):
    for i,row in enumerate(records):
        t,seq,s,c,pos,packet,unit,hud,*actual = row
        if s.obstructed:
            continue
        sample = estimate(trace_rows(packet),t,unit,s.heading_deg,model.parameters.km_per_second_per_knot)
        variants = [s]
        deployed = bool(actual and actual[0] is not None)
        if deployed:
            variants.append(actual[0])
        elif sample:
            variants.append(replace(s,speed_knots=blend_speed(s,c,sample,model.parameters)))
        correction=0.
        if len(variants)==2:
            if len(actual)>1 and actual[1] is not None:
                correction=actual[1]
            elif i and seq==records[i-1][1]+1:
                correction=spool_adjustment(variants[1],c,sample,model.parameters,t-records[i-1][0])
            variants.append(replace(variants[1],engine_power=variants[1].engine_power+correction)
                            if correction else variants[1])
        residual=(actual[2] or 0.) if len(actual)>2 else 0.
        if residual:
            variants[-1]=replace(variants[-1],engine_power=variants[-1].engine_power+residual)
        changes=0
        for j in range(i+1,min(i+13,len(records))):
            start,k,_,before,*_ = records[j-1]
            end,n,observed,controls,xy,*_ = records[j]
            parts = intervals(start,end,before,controls,keys[k])
            if n!=k+1 or not parts or observed.obstructed:
                break
            changes+=int(bool(keys[k]))
            for dt,order in parts:
                variants=[advance(model,v,order,dt) for v in variants]
            h=round(end-t)
            if h not in (1,3,5) or abs(end-t-h)>.23:
                continue
            dx,dz=xy[0]-pos[0],xy[1]-pos[1]
            errors=[1000*hypot(v.x-s.x-dx,v.north-s.north-dz) for v in variants]
            yield dict(seq=seq,h=h,residual_delta=residual,spool_delta=correction,spool_live=len(actual)>1 and actual[1] is not None,deployed=deployed,changes=changes,kn=s.speed_knots,hud=hud,gear=c.telegraph,
                       rudder=c.rudder,turn=s.rudder_fraction,fast=sample[0] if sample else None,
                       noise=sample[1] if sample else None,errors=errors,
                       heading=[abs((v.heading_deg-observed.heading_deg+180)%360-180) for v in variants])


def summarize(rows):
    out={}
    for h in (1,3,5):
        values=[v for v in rows if v['h']==h and v['fast'] is not None]
        for name,group in [('all',values),('slow',[v for v in values if abs(v['kn'])<12]),
                           ('multi',[v for v in values if v['changes']>=2])]:
            if group:
                out[f'{h}s_{name}']={'n':len(group),**{k:np.percentile([v[k] for v in group],[50,95],axis=0).round(3).tolist() for k in ('errors','heading')}}
    return out

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('sources',nargs='+',type=Path)
    p.add_argument('--out',required=True,type=Path)
    args=p.parse_args()
    model,_=load_shared_motion(ROOT,candidate_path='output/controlled-motion-candidate-v9.json')
    results={}
    for source in args.sources:
        rows=list(windows(*(from_raw(source,model) if source.is_dir() else from_compact(source,model)),model))
        name=source.name if source.is_dir() else source.parent.name
        if name in results:raise ValueError('duplicate source label')
        results[name]=rows
        print(name,summarize(rows).get('5s_all'),flush=True)
    args.out.write_text(json.dumps(results,separators=(',',':'),allow_nan=False))
