"""Measure placement residuals and native lock following without issuing inputs."""
import argparse,hashlib,json,statistics
from collections import defaultdict
from math import hypot,isfinite
from pathlib import Path

def number(value):
    return isinstance(value,(int,float)) and not isinstance(value,bool) and isfinite(value)

def review(rows,summary):
    groups=defaultdict(list)
    for row in rows:
        if row.get('placement_state')=='holding':groups[row['part']].append(row)
    completed={r['part']:r for r in summary.get('parts',[])};parts=[]
    for part,entries in groups.items():
        observations=[r['hold_observation'] for r in entries];scaled=[];marker_xy=[];missing=0
        for entry,observation in zip(entries,observations):
            # Marker comes from the slower full-state channel; its first sample
            # can still precede the last mouse packet. Preserve first placement
            # residual separately, and exclude 1s only from native marker drift.
            if entry.get('placement',{}).get('elapsed_seconds',999)<1:continue
            marker=observation.get('native_marker') or {};point=marker.get('position') or {}
            size=observation.get('stage_size_ui_pixels');distance=observation.get('target_distance_km')
            if (marker.get('behindCamera') is not False or not size or not all(number(v) and v>0 for v in size)
                or not number(distance) or distance<=0 or not all(number(point.get(k)) for k in ('x','y'))):
                missing+=1;continue
            # This deliberately reports a distance-scaled SCREEN offset. No
            # unverified camera matrix or physical armor intersection is assumed.
            marker_xy.append((point['x']-size[0]/2,point['y']-size[1]/2))
            scaled.append((point['x']-size[0]/2)*distance)
        events=[o['input_events_total'] for o in observations]
        own_input_free=bool(events) and len(set(events))==1 and all(o['input_packets_since_hold']==0 for o in observations)
        own_input_free=own_input_free and completed.get(part,{}).get('hold_input_packets')==0
        correct_lock=all(e.get('locked_ids')==[e.get('target_id')] for e in entries)
        projection_errors=[hypot(*o['projected_part_error_ui_pixels']) for o in observations]
        midpoint=statistics.median(scaled) if scaled else None
        span=max(scaled)-min(scaled) if scaled else None
        frustums=[o.get('camera_frustum_angle') for o in observations]
        stable_zoom=all(number(v) for v in frustums) and max(frustums)-min(frustums)<1e-8
        stages=[o.get('stage_size_ui_pixels') for o in observations]
        stable_stage=all(s==stages[0] for s in stages)
        parts.append({'part':part,'samples':len(entries),'hold_completed':part in completed,
            'hold_seconds':completed.get(part,{}).get('hold_seconds'),
            'controller_input_free_hold_verified':own_input_free,'physical_user_input_monitored':False,
            'correct_target_lock_throughout_observations':correct_lock,'stable_zoom':stable_zoom,'stable_stage':stable_stage,
            'missing_marker_observations':missing,
            'native_marker_settle_exclusion_seconds':1,
            'first_observed_placement_residual_ui_pixels':projection_errors[0],
            'projected_part_error_median_ui_pixels':statistics.median(projection_errors),
            'native_marker_offset_peak_to_peak_ui_pixels':[max(p[i] for p in marker_xy)-min(p[i] for p in marker_xy) for i in (0,1)] if marker_xy else None,
            'horizontal_screen_offset_times_range':{'median':midpoint,'peak_to_peak':span,
                'relative_peak_to_peak':span/abs(midpoint) if midpoint is not None and abs(midpoint)>1 else None},
            'target_distance_km_first_last':[observations[i].get('target_distance_km') for i in (0,-1)],
            'target_heading_degrees_first_last':[observations[i].get('target_heading_degrees') for i in (0,-1)]})
    return {'capture_id':summary.get('capture_id'),'state':'measured_hold_observations' if parts else 'no_hold_observations',
        'parts':parts,'runner_failure':summary.get('failure'),'actual_weapon_hits_verified':False,
        'interpretation':'Placement residual and passive relative-offset stability are separate measurements. Native marker is not an exact armor point. Range scaling is comparable only with stable zoom and stage.'}

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--run',type=Path,required=True);parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    payload=args.run.read_bytes();rows=[json.loads(l) for l in payload.splitlines() if l]
    summary=json.loads(args.run.with_name(args.run.stem+'-summary.json').read_text(encoding='utf-8'))
    result=review(rows,summary);result.update(source=str(args.run.resolve()),source_sha256=hashlib.sha256(payload).hexdigest())
    args.output.write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result,indent=2))
