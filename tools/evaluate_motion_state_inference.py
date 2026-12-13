"""Blind historical candidate matching; recorded controls are scoring labels only."""
import argparse,json,sys,hashlib
from dataclasses import replace
from pathlib import Path
from math import radians,degrees,pi,copysign,hypot,sin,cos
from collections import Counter
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionParameters
from wows_autopilot.propulsion import PropulsionState
from wows_autopilot.enemy_propulsion import EnemyPropulsionHypothesis,EnemySteeringHypothesis,rollout
from wows_autopilot.motion_hypothesis_filter import assess
from wows_autopilot.target_motion import slope
from wows_autopilot.enemy_motion_inference import MotionProfileHypothesis,infer_motion
from bisect import bisect_left
import statistics

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--shared-inference',action='store_true');args=parser.parse_args()
    folder=ROOT/'evidence/telemetry/trials/moving-aim-20261204T035530323569Z'
    source=folder/'propulsion-turn.jsonl';payload=source.read_bytes();rows=[json.loads(l) for l in payload.splitlines()]
    summary=json.loads((folder/'propulsion-turn-summary.json').read_text());context='/'.join(map(str,summary['context']))
    full={f['sequence']:f for f in (json.loads(l) for l in (folder/'frames.jsonl').read_bytes().splitlines())}
    profile=json.loads((ROOT/'output/live-motion-profile.json').read_text());parameters=MotionParameters(**profile['parameters'])
    ship_id=profile['ship_parameter_id'];p=parameters.propulsion;results=[]
    all_times=[r['game_clock'] for r in rows]
    def kinematic_speed(index):
        # Do not assume HUD speed is synchronized with position. Only previous
        # and current coordinates are used; no future observation is consumed.
        a,b=rows[index-1],rows[index];dt=b['game_clock']-a['game_clock']
        scale=full[b['sequence']]['world_units']['native_unit_meters']/1000
        dx=(b['position']['x']-a['position']['x'])*scale;dz=(b['position']['z']-a['position']['z'])*scale
        yaw=radians(b['heading_degrees']);sign=1 if dx*sin(yaw)+dz*cos(yaw)>=0 else -1
        return sign*hypot(dx,dz)/dt/parameters.km_per_second_per_knot
    for index in range(4,len(rows)-17,20):
        segment=rows[index:index+17];first=segment[0];last=segment[-1];frame=full[first['sequence']]
        if frame['own_ship']['parameter_binding']['parameter_id']!=ship_id:raise ValueError('recording/profile ship mismatch')
        target_id=frame['own_ship']['uiId'];observations=[]
        for offset,row in enumerate(segment):
            scale=full[row['sequence']]['world_units']['native_unit_meters']/1000
            observations.append({'sequence':row['sequence'],'game_clock':row['game_clock'],'speed_knots':kinematic_speed(index+offset),
                'heading_radians':radians(row['heading_degrees']),
                'position_km':(row['position']['x']*scale,row['position']['z']*scale)})
        past=rows[max(0,index-4):index+1];yaw=[]
        for row in past:
            angle=radians(row['heading_degrees'])
            if yaw:angle=yaw[-1][1]+(angle-yaw[-1][1]+pi)%(2*pi)-pi
            yaw.append((row['game_clock'],angle))
        omega=slope(yaw,1);speed=observations[0]['speed_knots'];equilibrium=p.power_forward*(speed/p.max_forward)**2 if speed>=0 else -p.power_reverse*(speed/p.max_reverse)**2
        powers=sorted(set((0.,equilibrium,p.power_forward if speed>=0 else -p.power_reverse)))
        full_yaw=speed*parameters.km_per_second_per_knot/parameters.turning_radius_km
        effective=max(-1.,min(1.,omega/full_yaw)) if abs(full_yaw)>1e-5 else 0.
        estimated_rudder=copysign(abs(effective)**(1/parameters.rudder_exponent),effective)
        initial_rudders=sorted(set((0.,estimated_rudder)));candidates=[]
        for gear in (-1,0,1,2,3,4):
            for power_index,power in enumerate(powers):
                for rudder in (-2,0,2):
                    for initial_index,initial_rudder in enumerate(initial_rudders):
                        name=f'g{gear}_p{power_index}_r{rudder}_i{initial_index}'
                        steering=EnemySteeringHypothesis(parameters,initial_rudder,((0,rudder),),
                            'Schlieffen-specific legacy steering parameters; hidden rudder candidate',ship_id)
                        candidates.append(EnemyPropulsionHypothesis(name,context,first['sequence'],target_id,p,
                            PropulsionState(speed,power,gear),gear,radians(first['heading_degrees']),omega,
                            'observed own-ship loadout profile for this recording','gear/power/rudder are enumerated hypotheses',ship_id,
                            steering=steering))
        if args.shared_inference:
            left,right=yaw[:3],yaw[-3:]
            gap=sum(t for t,a in right)/len(right)-sum(t for t,a in left)/len(left)
            angular_acceleration=(slope(right,1)-slope(left,1))/gap if gap>0 else None
            assessment=infer_motion(observations,[MotionProfileHypothesis('observed_loadout',ship_id,parameters,
                'observed own Schlieffen loadout; ship-specific empirical steering')],context=context,target_id=target_id,
                ship_parameter_id=ship_id,initial_turn_rate_rad_s=omega,
                initial_turn_acceleration_rad_s2=angular_acceleration,speed_source='position_difference')
            candidate_count=assessment['candidate_count'];transition_count=assessment['transition_candidate_count']
        else:
            assessment=assess(observations,candidates,context=context,target_id=target_id,ship_parameter_id=ship_id,speed_source='position_difference')
            transition_candidates=[]
            if not assessment['compatible_hypotheses']:
                # Search only predeclared fractions of the observed window. The
                # recorded throttle/rudder labels are still hidden at this stage.
                by_name={h.name:h for h in candidates};span=last['game_clock']-first['game_clock']
                for diagnostic in assessment['diagnostics'][:2]:
                    seed=by_name[diagnostic['name']]
                    for fraction in (.25,.5,.75):
                        at=span*fraction
                        for gear in (-1,0,1,2,3,4):
                            if gear==seed.commanded_gear:continue
                            transition_candidates.append(replace(seed,name=seed.name+f'_gear{gear}_at{fraction}',
                                gear_commands=((0,seed.commanded_gear),(at,gear))))
                        for rudder in (-2,0,2):
                            before=seed.steering.rudder_commands[0][1]
                            if rudder==before:continue
                            transition_candidates.append(replace(seed,name=seed.name+f'_rudder{rudder}_at{fraction}',
                                steering=replace(seed.steering,rudder_commands=((0,before),(at,rudder)))))
                            for gear in (-1,0,1,2,3,4):
                                if gear==seed.commanded_gear:continue
                                transition_candidates.append(replace(seed,name=seed.name+f'_both_g{gear}_r{rudder}_at{fraction}',
                                    gear_commands=((0,seed.commanded_gear),(at,gear)),
                                    steering=replace(seed.steering,rudder_commands=((0,before),(at,rudder)))))
                assessment=assess(observations,transition_candidates,context=context,target_id=target_id,
                    ship_parameter_id=ship_id,speed_source='position_difference')
            candidate_count=len(candidates)+len(transition_candidates);transition_count=len(transition_candidates)
        compatible=assessment['compatible_hypotheses'];controls={(r['telegraph'],r['rudder_command']) for r in segment}
        # Reveal controls only after matching to evaluate candidate coverage.
        truth=(last['telegraph'],last['rudder_command'])
        coverage=any((h.commanded_gear,h.steering.rudder_commands[0][1])==truth for h in compatible)
        result={'first_frame':first['sequence'],'last_frame':last['sequence'],'phase_label':last['phase'],
            'history_seconds':assessment['history_seconds'],'candidate_count':candidate_count,
            'transition_candidates_checked':transition_count,'inference_elapsed_seconds':assessment.get('elapsed_seconds'),'state':assessment['state'],
            'compatible_count':len(compatible),'compatible_controls':sorted(set((h.commanded_gear,h.steering.rudder_commands[0][1]) for h in compatible)),
            'recorded_controls_constant':len(controls)==1,'recorded_final_controls':truth,'true_controls_in_candidates':coverage,
            'best_diagnostics':assessment['diagnostics'][:3]}
        # Future samples are used only after candidate inference, for scoring.
        future_time=last['game_clock']+6;future_index=bisect_left(all_times,future_time)
        if compatible and future_index<len(rows):
            a,b=rows[future_index-1],rows[future_index];fraction=(future_time-a['game_clock'])/(b['game_clock']-a['game_clock'])
            def position(row):
                scale=full[row['sequence']]['world_units']['native_unit_meters']/1000
                return tuple(row['position'][axis]*scale for axis in ('x','z'))
            pa,pb=position(a),position(b);actual=tuple(pa[i]+fraction*(pb[i]-pa[i]) for i in (0,1))
            predictions=[rollout(observations[-1]['position_km'],h,6)['path'].at(6) for h in compatible]
            errors=[hypot(p[0]-actual[0],p[1]-actual[1])*1000 for p in predictions]
            diameter=max((hypot(a[0]-b[0],a[1]-b[1])*1000 for a in predictions for b in predictions),default=0)
            future_controls={(r['telegraph'],r['rudder_command']) for r in rows[index+16:future_index+1]}
            result['six_second_forecast']={'candidate_count':len(predictions),'minimum_candidate_error_m':min(errors),
                'maximum_candidate_error_m':max(errors),'median_candidate_error_m':statistics.median(errors),
                'candidate_region_diameter_m':diameter,'future_controls_remained_constant':future_controls=={truth}}
        results.append(result)
    steady=[r for r in results if r['recorded_controls_constant']]
    report={'source':str(source),'source_sha256':hashlib.sha256(payload).hexdigest(),'ship_parameter_id':ship_id,
        'controls_used_as_estimator_input':False,'free_ship_parameters_fitted':0,'states':dict(Counter(r['state'] for r in results)),
        'steady_control_windows':len(steady),'true_controls_retained_in_steady_windows':sum(r['true_controls_in_candidates'] for r in steady),
        'windows':results,'scope':'Own-ship position-derived speed, position and heading used as pseudo-enemy observations; one Schlieffen recording only.',
        'limitations':['Initial constant-control bank is expanded with one throttle/rudder/both transition only when none fits.',
                       'Partial rudder, repeated or separately timed changes and unknown equipment require additional candidates.',
                       'Compatibility is not a posterior probability or proof of actual hidden state.'],
        'live_enemy_state_inference_verified':False,'input_sent':False,'weapon_release_authorized':False}
    if args.shared_inference:
        report['limitations']=assessment['limitations'];report['inference_module']='wows_autopilot.enemy_motion_inference'
        durations=[r['inference_elapsed_seconds'] for r in results]
        report['inference_runtime_seconds']={'median':statistics.median(durations),'maximum':max(durations)}
    scores=[r['six_second_forecast'] for r in results if r.get('six_second_forecast',{}).get('future_controls_remained_constant')]
    report['six_second_constant_control_forecasts']={'windows':len(scores),
        'median_best_candidate_error_m':statistics.median(s['minimum_candidate_error_m'] for s in scores) if scores else None,
        'median_worst_candidate_error_m':statistics.median(s['maximum_candidate_error_m'] for s in scores) if scores else None,
        'median_candidate_region_diameter_m':statistics.median(s['candidate_region_diameter_m'] for s in scores) if scores else None}
    (ROOT/('output/joint-motion-inference-review.json' if args.shared_inference else 'output/motion-state-inference-review.json')).write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='windows'},indent=2))

if __name__=='__main__':main()
