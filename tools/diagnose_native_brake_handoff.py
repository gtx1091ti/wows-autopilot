"""Reconstruct the first native braking replan, including its rejected frame."""
import argparse,json,sys
from dataclasses import asdict,replace
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
from math import hypot
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.actuator_profile import motion_parameters
from wows_autopilot.heading_trial import HeadingTrial
from wows_autopilot.braking import braking_trajectory
from wows_autopilot.navigation_receipts import after_key
from wows_autopilot.control_rollout import Controls
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.static_map_dimensions import load_default_static_maps


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('log',type=Path);ap.add_argument('--output',type=Path,required=True);args=ap.parse_args()
    records=[json.loads(l) for l in args.log.read_text(encoding='utf8').splitlines()]
    rows=[r for r in records if r['kind']=='sample'];binding=next(r['binding'] for r in records if r['kind']=='route_bound')
    folder=args.log.parent;candidate=json.loads((folder/'frozen-candidate-kinematics.json').read_text(encoding='utf8'))
    p=motion_parameters(json.loads((folder/'source-snapshot/output/live-motion-profile.json').read_text()),candidate)
    observer=HeadingTrial(p,candidate['parameters']);builder=WorldBuilder(static_maps=load_default_static_maps())
    journal=folder/'probe-journal-full.jsonl'
    if not journal.exists():journal=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe')/('journal-'+folder.name+'-full.jsonl')
    last=rows[-1]['sequence']
    with journal.open(encoding='utf8') as stream:
        for line in stream:
            f=json.loads(line)
            if f['sequence']!=last+1:continue
            w=builder.build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc));own=next(s for s in w.ships if s.own)
            rows.append({'sequence':w.sequence,'game_clock':w.game_clock,'telegraph':w.telegraph,'rudder_command':w.rudder_command,'rudder_radians':w.rudder_radians,'speed_knots':w.speed_knots,
                'map_xy':own.map_xy,'native_position':f['own_ship']['position'],'heading_degrees':own.heading_degrees});break
    if rows[-1]['sequence']!=last+1:raise ValueError('rejected native frame is absent')
    inputs={r['sequence']:r for r in records if r['kind']=='input'};observed=[]
    for r in rows:
        world=SimpleNamespace(map_width_km=binding['width_km'],map_height_km=binding['height_km'],**{k:r[k] for k in ('game_clock','telegraph','rudder_command','rudder_radians','speed_knots')})
        own=SimpleNamespace(map_xy=r['map_xy'],native_xz=(r['native_position']['x'],r['native_position']['z']),heading_degrees=r['heading_degrees'])
        state,current=observer.observe(world,own);observed.append((state,current))
        if r['sequence'] in inputs:
            event=inputs[r['sequence']];observer.note_control(event['command_game_clock'],after_key(current,event['key']))
    state,current=observed[-1];before=observed[-2][0]
    a,b,c=rows[-3:];t=np.array([r['game_clock']-c['game_clock'] for r in (a,b,c)])
    positions=np.array([[r['native_position']['x'],r['native_position']['z']] for r in (a,b,c)])*.03
    velocity=np.array([np.polyfit(t,positions[:,i],2)[1] for i in (0,1)])
    quadratic_speed=float(np.linalg.norm(velocity)/p.km_per_second_per_knot)
    goal=np.array(binding['route_centered_km'][-1])+[binding['width_km']/2,binding['height_km']/2]
    prior=rows[-2]['heading_control'];remaining=max(0.,prior['braking_plan_release_at']-rows[-1]['game_clock'])
    def best(s,fine=False):
        choices=[]
        for rudder in (-2,-1,0,1,2):
            holds=list(np.arange(0.,12.01,.25)) if fine else [2.,4.,8.,12.,18.,28.]
            if rudder==rows[-2]['desired']['rudder']:holds.append(remaining)
            for hold in holds:
                r=braking_trajectory(observer.controller,s,current,rudder=rudder,rudder_hold_s=hold)
                end=r['trace'][-1][1];choices.append({'rudder':rudder,'hold_s':hold,'error_m':hypot(end.x-goal[0],end.north-goal[1])*1000})
        return sorted(choices,key=lambda x:x['error_m'])[:4]
    report={'sequence':rows[-1]['sequence'],'source':str(args.log),'state':asdict(state),'current':asdict(current),
        'previous_state':asdict(before),'previous_controls':asdict(observed[-2][1]),
        'previous_game_clock':rows[-2]['game_clock'],'game_clock':rows[-1]['game_clock'],
        'prior_speed_knots':before.speed_knots,'quadratic_speed_knots':quadratic_speed,'world_speed_knots':rows[-1]['speed_knots'],
        'remaining_plan_s':remaining,'current_observer_best':best(state),'fine_hold_best':best(state,True),
        'quadratic_velocity_best':best(replace(state,speed_knots=quadratic_speed)),
        'goal_world_km':goal.tolist(),'prior_review':{k:v for k,v in prior.items() if k!='predicted_path'},'native_inputs':0}
    args.output.write_text(json.dumps(report,indent=2),encoding='utf8');print(json.dumps({k:v for k,v in report.items() if k!='prior_review'},indent=2))


if __name__=='__main__':main()
