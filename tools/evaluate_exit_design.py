"""Compare 30/90-second implications and early/late withdrawal, offline only."""
import json,sys
from pathlib import Path
from dataclasses import asdict
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionParameters,MotionState,Controls,rollout
from wows_autopilot.enemy_hypotheses import EnemyBounds,BRANCHES
from wows_autopilot.exit_evaluation import evaluate_exit

p=MotionParameters(**json.loads((ROOT/'output/live-motion-profile.json').read_text())['parameters'])
initial=MotionState(0,0,0,25.575,0,0,p.propulsion.power_forward*.75**2,3,False)
current=Controls(3,0)
programs={'hold_course':[(Controls(3,0),90)],'accelerate_straight':[(Controls(4,0),90)],'stop':[(Controls(0,0),90)],'reverse':[(Controls(-1,0),90)]}
for side in (-1,1):
    for duration in (32,40,48,56):
        programs[('port' if side<0 else 'starboard')+'_turn_'+str(duration)]=[(Controls(4,side*2),duration),(Controls(4,0),90-duration)]
cases=[]
for distance,own_heading in ((10,0),(14,0),(18,0),(20,0),(10,150)):
    initial=MotionState(0,0,own_heading,25.575,0,0,p.propulsion.power_forward*.75**2,3,False)
    contact={'id':'bb','kind':'Battleship','x':0,'north':distance,'vx':0,'vn':-20*.0026854}
    bounds={'bb':EnemyBounds(30*.0026854,.0015,.002,2,.25,'synthetic BB bounds: 30 kn ceiling, 2 deg/s yaw; not enemy measurements')}
    alternatives=[]
    for name,program in programs.items():
        trajectory=rollout(initial,program,p,initial_controls=current)
        blocked=lambda x,n:abs(x)>=23.5 or abs(n)>=23.5
        result=evaluate_exit(trajectory,[contact],bounds,blocked)
        short=evaluate_exit([row for row in trajectory if row[0]<=30],[contact],bounds,blocked)
        alternatives.append({'name':name,'program':[{'controls':asdict(c),'seconds':d} for c,d in program],
                             'at_30_seconds':short,'at_90_seconds':result})
    # This ranking explains differences only; no execution authority is granted.
    ranked=sorted(alternatives,key=lambda a:(not a['at_90_seconds']['exit_supported_in_tested_branches'],
                   a['at_90_seconds']['maximum_severe_exposure_seconds'],-a['at_90_seconds']['minimum_terminal_separation_km']))
    summary={'initial_distance_km':distance,'initial_own_heading':own_heading,
             'supported_exits':[a['name'] for a in alternatives if a['at_90_seconds']['exit_supported_in_tested_branches']],
             'best_tested_program':ranked[0]['name'],'maximum_severe_exposure_seconds':ranked[0]['at_90_seconds']['maximum_severe_exposure_seconds'],
             'nonclosing_at_end_in_all_branches':ranked[0]['at_90_seconds']['nonclosing_at_end_in_all_branches'],
             'minimum_distance_during_best_program_km':min(r['min_distance_km'] for r in ranked[0]['at_90_seconds']['branches']),
             'worst_terminal_distance_km':ranked[0]['at_90_seconds']['minimum_terminal_separation_km']}
    cases.append({'summary':summary,'own_initial':asdict(initial),'alternatives':alternatives,'enemy':contact,'enemy_bounds':asdict(bounds['bb'])})
    print(json.dumps(summary),flush=True)
report={'purpose':'offline pre-design of branch-aware exit evaluation','game_inputs_sent':0,'synthetic_cases':True,
        'own_parameters':asdict(p),'own_initial_controls':asdict(current),
        'programs_per_case':len(programs),'enemy_branches_per_program':len(BRANCHES),'cases':cases,
        'arena':'synthetic open water within 48 x 48 km bounds; not a reconstructed real map',
        'scope':'finite fixed-program comparison; a receding-horizon global planner is not yet built',
        'global_guarantee':False,'live_verified':False}
(ROOT/'output/exit-design-evaluation.json').write_text(json.dumps(report,indent=2))
