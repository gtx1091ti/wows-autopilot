"""Reanchor causally, then predict motion with recorded future control commands only."""
import argparse
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import numpy as np

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionParameters,Controls
from wows_autopilot.heading_trial import HeadingTrial
from wows_autopilot.heading_capture import signed
from wows_autopilot.navigation_receipts import receipt_programs
from wows_autopilot.actuator_profile import motion_parameters
from wows_autopilot.control_envelope import physics_signature


def pose_error(predicted,truth):
    dx,dn=predicted.x-truth.x,predicted.north-truth.north
    angle=np.radians(predicted.heading_deg)
    return np.array((np.hypot(dx,dn)*1000,signed(predicted.heading_deg-truth.heading_deg),
                     predicted.speed_knots-truth.speed_knots,
                     (dx*np.sin(angle)+dn*np.cos(angle))*1000,
                     (dx*np.cos(angle)-dn*np.sin(angle))*1000))


def load_history(path,candidate,receipt_controls=False,*,observer_class=HeadingTrial):
    records=[json.loads(l) for l in path.read_text(encoding='utf8').splitlines()]
    start=next(r for r in records if r['kind']=='started')
    width,height=start['map_dimensions']
    if start['context'][3]=='IDS_SPACES/00_CO_OCEAN':
        if [width,height]!=[36.,36.]:raise ValueError('unexpected Ocean frame dimensions')
    else:
        binding=next((r['binding'] for r in records if r['kind']=='route_bound'),None)
        if (not binding or binding['context']!=start['context'][:2] or binding['map']!=start['context'][3] or
                [binding['width_km'],binding['height_km']]!=[width,height] or
                binding['metric_proof'].get('scope')!='current_frame' or
                binding['metric_proof'].get('source')!='versioned_space_settings_and_same_frame_minimap_transform'):
            raise ValueError('same-context source-bound metric route map required')
    rows=[r for r in records if r['kind']=='sample']
    if abs(rows[0]['speed_knots'])>.1 or rows[0]['telegraph']!=0 or rows[0]['rudder_command']!=0:
        raise ValueError('stationary-neutral initial history required to infer engine state')
    p=motion_parameters(json.loads((ROOT/'output/live-motion-profile.json').read_text(encoding='utf8')),candidate)
    observer=observer_class(p,candidate['parameters']);states=[];controls=[]
    programs,timings=receipt_programs(records) if receipt_controls else (None,[])
    for r in rows:
        w=SimpleNamespace(map_width_km=width,map_height_km=height,game_clock=r['game_clock'],telegraph=r['telegraph'],
                          rudder_command=r['rudder_command'],rudder_radians=r['rudder_radians'],speed_knots=r['speed_knots'])
        own=SimpleNamespace(map_xy=r['map_xy'],native_xz=(r['native_position']['x'],r['native_position']['z']),heading_degrees=r['heading_degrees'])
        s,c=observer.observe(w,own);states.append(s);controls.append(c)
        if receipt_controls:
            for event in timings:
                if event['source_sequence']==r['sequence']:
                    observer.note_control(event['at'],event['controls'])
    t=np.array([r['game_clock'] for r in rows])
    return rows,observer,states,controls,programs,timings,t


def evaluate(path,candidate,receipt_controls=False):
    rows,observer,states,controls,programs,timings,t=load_history(path,candidate,receipt_controls)
    windows={}
    for horizon in (5,10,20,30,45,60):
        errors=[];details=[];excursions=[]
        for i in range(4,len(rows),4):
            end=int(np.searchsorted(t,t[i]+horizon))
            if end>=len(rows):break
            predicted=states[i];maximum=np.zeros(5)
            for j in range(i,end):
                segments=programs[j] if receipt_controls else [(controls[j],t[j+1]-t[j])]
                for applied,remaining in segments:
                    while remaining>1e-8:
                        dt=min(.1,remaining);predicted=observer.controller.advance(predicted,applied,dt);remaining-=dt
                maximum=np.maximum(maximum,np.abs(pose_error(predicted,states[j+1])))
            excursions.append(maximum)
            truth=states[end];distance=np.hypot(predicted.x-truth.x,predicted.north-truth.north)*1000
            dx,dn=predicted.x-truth.x,predicted.north-truth.north;angle=np.radians(predicted.heading_deg)
            longitudinal=(dx*np.sin(angle)+dn*np.cos(angle))*1000;lateral=(dx*np.cos(angle)-dn*np.sin(angle))*1000
            errors.append((distance,signed(predicted.heading_deg-truth.heading_deg),predicted.speed_knots-truth.speed_knots,longitudinal,lateral))
            details.append({'start_elapsed':rows[i]['elapsed'],'start_phase':rows[i]['phase'],
                            'initial_speed_knots':states[i].speed_knots,'final_observed_speed_knots':truth.speed_knots,
                            'final_predicted_speed_knots':predicted.speed_knots,'position_error_m':float(distance),
                            'heading_error_deg':signed(predicted.heading_deg-truth.heading_deg)})
        a=np.array(errors);peak=np.max(excursions,axis=0)
        windows[str(horizon)]={'windows':len(errors),'position_rmse_m':float(np.sqrt(np.mean(a[:,0]**2))),
            'position_p95_m':float(np.percentile(a[:,0],95)),'position_max_m':float(a[:,0].max()),
            'heading_rmse_deg':float(np.sqrt(np.mean(a[:,1]**2))),'speed_rmse_knots':float(np.sqrt(np.mean(a[:,2]**2))),
            'heading_max_deg':float(max(abs(a[:,1]))),'speed_max_knots':float(max(abs(a[:,2]))),
            'longitudinal_max_m':float(max(abs(a[:,3]))),'lateral_max_m':float(max(abs(a[:,4]))),
            'sampled_excursion_max':dict(zip(('position_m','heading_deg','speed_knots','longitudinal_m','lateral_m'),map(float,peak))),
            'worst_windows':sorted(details,key=lambda d:d['position_error_m'],reverse=True)[:5]}
    return {'source':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'windows':windows,
            'observed_speed_range_knots':[min(s.speed_knots for s in states),max(s.speed_knots for s in states)],
            'observed_telegraph_states':sorted(set(c.telegraph for c in controls)),
            'control_timing':'receipts' if receipt_controls else 'observed frame boundaries',
            'excursion_sampling':'all recorded frames within each forecast window; no claim between observations',
            'estimated_legacy_receipts':sum(r['estimated'] for r in timings)}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('paths',type=Path,nargs='+')
    p.add_argument('--candidate',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--receipt-controls',action='store_true');args=p.parse_args()
    candidate=json.loads(args.candidate.read_text(encoding='utf8'))
    report={'candidate':str(args.candidate),'candidate_sha256':hashlib.sha256(args.candidate.read_bytes()).hexdigest(),
            'physics_signature':physics_signature(candidate),
            'model_code_sha256':{name:hashlib.sha256((ROOT/'wows_autopilot'/name).read_bytes()).hexdigest()
                                 for name in ('control_rollout.py','propulsion.py','motion_dynamics.py','heading_capture.py','heading_trial.py','position_speed.py','actuator_profile.py','navigation_receipts.py')},
            'motion_profile_sha256':hashlib.sha256((ROOT/'output/live-motion-profile.json').read_bytes()).hexdigest(),
            'causal_initial_observer':True,'future_controls':'recorded key receipt timing' if args.receipt_controls else 'recorded acknowledged discrete commands; assumed known to isolate plant forecast',
            'future_speed_rudder_heading_position_not_used':True,'runtime_deployed_by_evaluator':False,
            'runs':[evaluate(path,candidate,args.receipt_controls) for path in args.paths],
            'limitations':['Not full controller/path following: future controls are supplied from the record.',
                          'Versioned .03 km/native-unit conversion with explicit map/frame binding; no terrain or hull collision evaluation.',
                          'Records used during model development are retrospective, not unseen tests.']}
    args.output.write_text(json.dumps(report,indent=2),encoding='utf8');print(json.dumps(report,indent=2))


if __name__=='__main__':main()
