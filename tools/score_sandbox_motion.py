"""Score issued helm forecasts retained in compact VM replays.

The sent forecast uses arena km, while observed minimap positions use normalized
coordinates with north pointing up. No planned course is treated as an input.
"""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
import argparse
import hashlib
import json
import math
from pathlib import Path
import statistics
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.score_published_helm_forecasts import pose_at,validate_steps
from wows_autopilot.sandbox_replay_codec import iter_frames


def summary(rows):
    out={'n':len(rows)}
    for name in ('position_m','displacement_m','heading_deg','start_position_m'):
        v=sorted(abs(r[name]) for r in rows)
        if v:
            out[name]={k:round(x,4) for k,x in (
                ('median',statistics.median(v)),('p95',v[math.ceil(.95*len(v))-1]),('max',v[-1]))}
    return out


def finite(*xs):
    return all(type(x) in (int,float) and math.isfinite(x) for x in xs)


def observations(states):
    identity=None
    samples={};sources={}
    receipts={}
    dimensions=[]
    cutoff=math.inf
    for state in states:
        seq=state.get('source_frame')
        t=state.get('game_clock')
        if state.get('input_handoff') and finite(t):
            cutoff=min(cutoff,t)
        for op in state.get('operations') or ():
            if op.get('kind')!='navigation_key' or not op.get('input_inserted'):continue
            key=(op['observed_sequence'],op['now_game'],op['key'])
            if not finite(key[1]):raise ValueError('invalid input clock')
            if key in receipts and receipts[key]!=op:raise ValueError('conflicting duplicate input')
            receipts[key]=op
        board=state.get('sandbox') or {}
        arena=board.get('map') or {}
        own=next((s for s in board.get('ships',()) if s.get('team')=='own'),None)
        if not own or seq is None or not finite(t):continue
        if not own.get('alive'):
            cutoff=min(t,cutoff)
            continue
        context=(state['capture_id'],arena['name'],own['id'],own['parameter_id'])
        if identity is not None and context!=identity:raise ValueError('mixed battle, map or ship')
        identity=context
        if not arena.get('metric_scale_known') or not finite(arena.get('width_km'),arena.get('height_km')):continue
        if arena.get('coordinate_frame')!='normalized_minimap_top_left':raise ValueError('unrecognized map projection')
        w,h=arena['width_km'],arena['height_km']
        if w<=0 or h<=0:raise ValueError('invalid map dimensions')
        if arena.get('metric_scale_source') in ('owned_projection_affine_axes','static_map_current_frame_dimensions'):
            dimensions.append((w,h))
        if not finite(own.get('x'),own.get('y'),own.get('heading')):continue
        sample=(t,own['x'],own['y'],own['heading'],state.get('battle_time'))
        source=(state.get('motion_observation') or {}).get('position_source')
        if seq in samples and samples[seq]!=sample:
            # The terminal display can repeat a live frame using the raw marker.
            previous=samples[seq]
            if (previous[0]!=t or previous[3:]!=sample[3:] or
                    {sources[seq],source} not in ({'native_affine','map_marker'},{'native_settled','map_marker'},{'native_settled','native_affine'})):
                raise ValueError('conflicting pose in same source frame')
            if sources[seq]=='native_affine' or source=='map_marker':continue
        samples[seq]=sample;sources[seq]=source
    if not samples or not dimensions:raise ValueError('no known metric map scale or live own poses')
    # The independent early distance estimates can move by hundreds of metres. Use one
    # confirmed scale for the whole replay, and reject conflicting map bindings.
    width,height=(statistics.median(axis) for axis in zip(*dimensions))
    if any(abs(w-width)>.01 or abs(h-height)>.01 for w,h in dimensions):
        raise ValueError('conflicting bound dimensions')
    samples={i:(t,x*width,(1-y)*height,heading,timer) for i,(t,x,y,heading,timer) in sorted(samples.items()) if t<cutoff}
    if not samples:raise ValueError('no live samples before handoff')
    times=[s[0] for s in samples.values()]
    if any(t2<=t1 for t1,t2 in zip(times,times[1:])):raise ValueError('unordered source clocks')
    info=dict(position_sources=dict(Counter(sources.values())),capture=identity[0],map=identity[1],parameter_id=identity[3],width_km=width,height_km=height)
    return info,samples,sorted(receipts.values(),key=lambda r:r['now_game'])


def audit(states):
    info,samples,receipts=observations(states)
    times=[s[0] for s in samples.values()]
    poses=[s[1:4] for s in samples.values()]
    axes=Counter()
    reasons=Counter()
    windows=[]
    groups=defaultdict(list)
    used=set()
    for i,r in enumerate(receipts):
        f=r.get('sent_step_forecast')
        if not f:continue
        if r['now_game']!=f['sent_game_clock'] or r['observed_sequence']!=f['source_frame']:
            raise ValueError('forecast and receipt mismatch')
        validate_steps(f,receipts,i)
        first=i-len(f['steps'])+1
        if used.intersection(range(first,i+1)):raise ValueError('overlapping forecast groups')
        used.update(range(first,i+1))
        mode='+'.join(sorted(s['axis'] for s in f['steps']))
        axes[mode]+=1
        seq=f['source_frame']
        if seq not in samples:
            reasons['source_missing']+=1
            continue
        t=f['sent_game_clock']
        if not 0<=t-samples[seq][0]<=1.5:
            reasons['source_stale']+=1
            continue
        timer=samples[seq][4]
        if timer==0:
            reasons['prebattle_timer_zero']+=1
            continue
        next_time=receipts[i+1]['now_game'] if i+1<len(receipts) else math.inf
        end=bisect_left(times,next_time)-1
        if end<0 or times[end]<=t:
            reasons['no_pose_before_change']+=1
            continue
        start=pose_at(times,poses,t)
        if start is None:
            reasons['observation_gap_at_send']+=1
            continue
        pts=f['points']
        pt_times=[p['seconds'] for p in pts]
        if not pt_times or pt_times[0]!=0 or any(b<=a for a,b in zip(pt_times,pt_times[1:])):
            raise ValueError('invalid forecast time axis')
        pp=[(p['x'],p['north'],p['heading']) for p in pts]
        if not all(finite(*p) for p in pp):raise ValueError('invalid forecast pose')
        sx,sn=pp[0][0]-start[0],pp[0][1]-start[1]
        horizons=[(str(h)+'s',h) for h in (1,3,5) if h<=pt_times[-1]]
        if t<next_time<=t+pt_times[-1]:
            horizons.append(('before_change',times[end]-t))
        for tag,h in horizons:
            j=end if tag=='before_change' else bisect_left(times,t+h)
            if j>end:continue
            if any(times[k]-times[k-1]>1 for k in range(bisect_right(times,t),j+1)):
                reasons['window_gap']+=1
                continue
            actual=poses[j] if tag=='before_change' else pose_at(times,poses,t+h)
            planned=pose_at(pt_times,pp,h)
            if actual is None or planned is None:continue
            dx,dn=planned[0]-actual[0],planned[1]-actual[1]
            row=dict(seq=seq,sent=t,axes=mode,tag=tag,seconds=h,controls=f['controls'],
                position_source=f.get('position_source') or 'map_marker',position_m=math.hypot(dx,dn)*1000,start_position_m=math.hypot(sx,sn)*1000,
                displacement_m=math.hypot(dx-sx,dn-sn)*1000,heading_deg=(planned[2]-actual[2]+180)%360-180)
            windows.append(row)
            groups[tag].append(row)
    return dict(**info,source_frames=len(times),receipts=len(receipts),unmatched_receipts=len(receipts)-len(used),
                by_axes=dict(axes),exclusions=dict(reasons),metrics={k:summary(v) for k,v in groups.items()},windows=windows)


def score(path):
    # iter_lines supports tailing partial files for display. Evaluation needs
    # a closed gzip stream with a valid footer and a final newline.
    import gzip
    with gzip.open(path,'rb') as stream:
        last=b''
        for line in stream:last=line
        if not last.endswith(b'\n'):raise ValueError('incomplete sandbox replay')
    result=audit(iter_frames(path,with_tracks=False))
    with path.open('rb') as stream:result['sha256']=hashlib.file_digest(stream,'sha256').hexdigest()
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('replays',nargs='+',type=Path)
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    results=[score(a) for a in args.replays]
    args.output.write_text(json.dumps(results,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')
    for r in results:print(r['capture'],r['receipts'],r['unmatched_receipts'],list(r['metrics']))

