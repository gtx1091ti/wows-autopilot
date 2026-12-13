"""Read archived frames to validate reload UI units against the game clock; no IO."""
import argparse
import hashlib
import json
from pathlib import Path
from statistics import median
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.main_reload_observation import decode_main_reload


def review(frames, schema):
    context=None;previous=None;rates={};edges={};spans={};reasons=[];count=0;parameter=None;gun_ids=None
    for frame in frames:
        current=decode_main_reload(frame,schema,frame.get('game_clock'))
        if current['state']!='reload_progress_candidate':
            previous=None
            continue
        binding=(*current['context'],current['own_id'],frame['game_version'],
            (frame.get('probe_sampling',{}).get('capture_limits') or {}).get('id'))
        if context is None:context=binding
        elif context!=binding:
            reasons.append('mixed_capture_or_ship_context');break
        parameter=(frame['own_ship'].get('parameter_binding') or {}).get('parameter_id')
        ids=set(current['progress_by_gun'])
        if gun_ids is None:gun_ids=ids
        elif gun_ids!=ids:
            reasons.append('main_gun_identity_set_changed');break
        count+=1
        if previous:
            dt=current['observed_at']-previous['observed_at']
            if dt<=0:
                reasons.append('nonadvancing_game_clock');break
            if dt<=.8:
                for identity,row in current['progress_by_gun'].items():
                    before=previous['progress_by_gun'][identity]
                    if before['state']=='RELOAD' and row['state']=='RELOAD' and row['max']==before['max']:
                        delta=row['value']-before['value']
                        if delta>0:
                            rates.setdefault(identity,[]).append(delta/dt)
                            spans[identity]=spans.get(identity,0)+dt
                    if before['state']=='RELOAD' and row['state']=='READY':
                        if before['remaining_ui_units']<=dt+.3:
                            edges[identity]=edges.get(identity,0)+1
        previous=current
    for identity in sorted(gun_ids or []):
        values=rates.get(identity,[])
        if len(values)<4 or spans.get(identity,0)<2:
            reasons.append('insufficient_reload_progress:'+identity)
        elif not (.95<=median(values)<=1.05 and sum(.85<=v<=1.15 for v in values)/len(values)>=.95):
            reasons.append('progress_not_game_seconds:'+identity)
        if not edges.get(identity):reasons.append('missing_matching_ready_edge:'+identity)
    if not count:reasons.append('no_bound_progress_observations')
    return dict(state='reload_units_supported_by_recording' if not reasons else 'reload_units_not_verified',
        live_verified=False, seconds_per_unit=1. if not reasons else None,
        unit_semantics_supported=not reasons, build=schema['build'],own_parameter_id=parameter,
        semantics='same_main_gun_progress_max_minus_value',context=context,candidate_frames=count,
        median_progress_per_game_second={k:median(v) for k,v in rates.items()},ready_edges=edges,reasons=reasons,
        gameplay_inputs=0,weapon_release_authorized=False,
        limitation='Recording provenance and live UI binding must be reviewed before promoting to live_verified.')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--frames',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    schema=json.loads((ROOT/'assets/ui/13699633/weapon-ui-schema.json').read_text())
    raw=args.frames.read_bytes()
    result=review((json.loads(line) for line in raw.decode('utf8').splitlines() if line.strip()),schema)
    result.update(evidence_path=str(args.output.resolve()),frames_path=str(args.frames.resolve()),
                  frames_sha256=hashlib.sha256(raw).hexdigest())
    args.output.write_text(json.dumps(result,indent=2),encoding='utf8')
    print(json.dumps(result))

if __name__=='__main__':main()
