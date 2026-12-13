"""Compare the recorded braking trigger, predicted stopping point and actual stop."""
import argparse,json,hashlib
from pathlib import Path
import sys
from datetime import datetime,timezone
from types import SimpleNamespace
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.actuator_profile import motion_parameters
from wows_autopilot.heading_trial import HeadingTrial
from wows_autopilot.control_rollout import Controls,rollout
from wows_autopilot.navigation_receipts import receipt_programs
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.control_envelope import physics_signature,model_source_hashes


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('path',type=Path);ap.add_argument('--output',type=Path,required=True)
    ap.add_argument('--candidate',type=Path);args=ap.parse_args()
    folder=args.path.parent;records=[json.loads(l) for l in args.path.read_text(encoding='utf8').splitlines()];rows=[r for r in records if r['kind']=='sample']
    binding=next((r['binding'] for r in records if r['kind']=='route_bound'),None)
    start_record=next(r for r in records if r['kind']=='started')
    width,height=start_record['map_dimensions'];goal=np.array(binding['route_centered_km'][-1])+[width/2,height/2] if binding else None
    tail_from_journal=False
    if not any(abs(r['speed_knots'])<.05 and r['telegraph']==0 and ((r.get('heading_control') or {}).get('stopping') or r.get('phase')=='stop') for r in rows):
        journal=folder/'probe-journal-full.jsonl'
        if not journal.exists():journal=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe')/('journal-'+folder.name+'-full.jsonl')
        builder=WorldBuilder(static_maps=load_default_static_maps());last=rows[-1]['sequence']
        with journal.open(encoding='utf8') as stream:
            for line in stream:
                f=json.loads(line)
                if f['sequence']<=last:continue
                w=builder.build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc));own=next(s for s in w.ships if s.own)
                r={'kind':'sample','sequence':w.sequence,'utc':f['utc'],'game_clock':w.game_clock,'elapsed':w.game_clock-rows[0]['game_clock'],
                   'map_xy':own.map_xy,'x_km':own.map_xy[0]*width,'north_km':(1-own.map_xy[1])*height,'native_position':f['own_ship']['position'],
                   'heading_degrees':own.heading_degrees,'speed_knots':w.speed_knots,'telegraph':w.telegraph,'rudder_command':w.rudder_command,
                   'rudder_radians':w.rudder_radians,'phase':'stop_recovery_observation','heading_control':{'stopping':True}}
                rows.append(r);records.append(r);tail_from_journal=True
                if abs(w.speed_knots)<.05 and w.telegraph==0:break
    candidate_path=args.candidate or folder/'frozen-candidate-kinematics.json'
    candidate=json.loads(candidate_path.read_text(encoding='utf8'));profile=json.loads((folder/'source-snapshot/output/live-motion-profile.json').read_text(encoding='utf8'))
    observer=HeadingTrial(motion_parameters(profile,candidate),candidate['parameters']);programs,receipts=receipt_programs(records);states=[];controls=[]
    for r in rows:
        w=SimpleNamespace(map_width_km=width,map_height_km=height,game_clock=r['game_clock'],telegraph=r['telegraph'],rudder_command=r['rudder_command'],rudder_radians=r['rudder_radians'],speed_knots=r['speed_knots'])
        own=SimpleNamespace(map_xy=r['map_xy'],native_xz=(r['native_position']['x'],r['native_position']['z']),heading_degrees=r['heading_degrees'])
        state,current=observer.observe(w,own);states.append(state);controls.append(current)
        for event in receipts:
            if event['source_sequence']==r['sequence']:observer.note_control(event['at'],event['controls'])
    i=next(i for i,r in enumerate(rows) if (r.get('heading_control') or {}).get('stopping') or r.get('phase')=='stop' and abs(r['speed_knots'])>1)
    j=next(j for j in range(i,len(rows)) if abs(rows[j]['speed_knots'])<.05 and rows[j]['telegraph']==0)
    state=states[i];truth=states[j];current=controls[i]
    if goal is None:goal=np.array([truth.x,truth.north])
    trace=rollout(state,[(Controls(0,0),70)],observer.parameters,dt=.5,initial_controls=current,feedback_period=.5,step_function=observer.controller.advance,initial_input_delay=.12)
    predicted=trace[-1][1]
    recorded_prediction=state
    for index in range(i,j):
        for applied,remaining in programs[index]:
            while remaining>1e-8:
                dt=min(.1,remaining);recorded_prediction=observer.controller.advance(recorded_prediction,applied,dt);remaining-=dt
    def outcome(s):return {'position_km':[s.x,s.north],'target_error_m':float(np.linalg.norm([s.x-goal[0],s.north-goal[1]])*1000),'speed_knots':s.speed_knots,'heading_deg':s.heading_deg}
    report={'source':str(args.path),'source_sha256':hashlib.sha256(args.path.read_bytes()).hexdigest(),
            'candidate':str(candidate_path),'physics_signature':physics_signature(candidate),'model_code_sha256':model_source_hashes(),
            'brake_start_elapsed':rows[i]['elapsed'],'brake_start':outcome(state),'initial_engine_power_model':state.engine_power,
            'remaining_route_m':(rows[i].get('heading_control') or {}).get('remaining_km',0)*1000,'predicted_neutral_stop':outcome(predicted),
            'prediction_with_recorded_steering_to_observed_stop':outcome(recorded_prediction),'observed_stop':outcome(truth),
            'observed_braking_time_s':rows[j]['game_clock']-rows[i]['game_clock'],
            'predicted_braking_time_s':next((t for t,s in trace if abs(s.speed_knots)<.05),None),
            'neutral_stop_distance_m':sum(np.hypot(b.x-a.x,b.north-a.north) for (_,a),(_,b) in zip([(0,state)]+trace,trace))*1000,
            'observed_braking_path_m':sum(np.hypot(states[k+1].x-states[k].x,states[k+1].north-states[k].north) for k in range(i,j))*1000,
            'recorded_controls_stop_prediction_error_m':float(np.hypot(recorded_prediction.x-truth.x,recorded_prediction.north-truth.north)*1000),
            'input_authority':False,'not_a_counterfactual_live_trial':True,'observed_tail_from_journal':tail_from_journal,
            'position_goal_was_requested':binding is not None}
    args.output.write_text(json.dumps(report,indent=2),encoding='utf8');print(json.dumps(report,indent=2))


if __name__=='__main__':main()
