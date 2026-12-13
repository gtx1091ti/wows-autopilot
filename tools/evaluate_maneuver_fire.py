"""Conditional open/fire/recover planning with sourced Schlieffen motion/arcs."""
import json,sys,time
from dataclasses import asdict,replace
from pathlib import Path
from math import sin,cos,radians
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionParameters,MotionState,Controls,ControlRolloutPlanner,rollout
from wows_autopilot.firing_arcs import FiringEnvelope,compile_envelope
from wows_autopilot.maneuver_fire_window import MainFireWindow,evaluate_main_window


def main():
    profile=json.loads((ROOT/'output/live-motion-profile.json').read_text())
    p=MotionParameters(**profile['parameters'])
    bundle=json.loads((ROOT/'assets/parameters/13699633/PGSB210_Schlieffen.json').read_text())
    reference=json.loads((ROOT/'output/shiptool-schlieffen-reference.json').read_text())['ships'][0]
    envelope=FiringEnvelope(compile_envelope(bundle,reference));planner=ControlRolloutPlanner(p,envelope)
    initial=MotionState(0,0,0,17.05,0,0,p.propulsion.power_forward*.25,2,False);current=Controls(2,0)
    target={'id':'B','kind':'Battleship','x':10*sin(radians(25)),'north':10*cos(radians(25)),
            'vx':0,'vn':0,'velocity_known':True,'torpedo_capable':False,'line_of_fire_known_clear':True}
    window=MainFireWindow('B','synthetic-fire-window',42,2,16,30,18,'synthetic initial reload-ready assumption',True)
    cases=[('stationary_target',[target],window,lambda *args:True),
           ('crossing_target',[dict(target,vx=.05)],window,lambda *args:True),
           ('unknown_reload',[target],replace(window,ready_at_window_start=None),lambda *args:True),
           ('unknown_shell_path',[target],window,None),
           ('blocked_shell_path',[target],window,lambda *args:False),
           ('crossfire',[target,dict(target,id='C',x=8,north=0)],window,lambda *args:True)]
    rows=[]
    for name,contacts,request,clear in cases:
        baseline=planner.decide(initial,current,(0,10),contacts)
        started=time.perf_counter()
        decision=planner.decide(initial,current,(0,10),contacts,main_window=request,fire_path_clear=clear)
        result={'case':name,'contacts':contacts,'request':asdict(request),'baseline':baseline,'decision':decision,
                'planning_seconds':time.perf_counter()-started,
                'checks':{'no_game_execution':decision['execute'] is False,
                          'no_fire_permission':decision['engagement']['main_fire_window']['weapon_release_authorized'] is False}}
        if name in ('unknown_reload','unknown_shell_path','blocked_shell_path'):
            result['checks']['no_unsupported_reward']=decision['score']==baseline['score'] and decision['control']==baseline['control']
        if name=='stationary_target':
            result['checks']['supported_window_found']=decision['engagement']['main_fire_window']['conditional_window_supported']
            result['checks']['no_severe_side_exposure']=decision['risks']['broadside']==0
        if name=='crossfire':result['checks']['recovery_not_falsely_claimed']=not decision['engagement']['main_fire_window']['conditional_window_supported']
        rows.append(result)
        print(json.dumps({'case':name,'control':decision['control'],'supported_candidates':decision['conditional_main_window_candidate_count'],
                          'selected_window':decision['engagement']['main_fire_window'],'checks':result['checks']}),flush=True)
    counter_examples=[]
    for counter_seconds in (8,12):
        program=[(Controls(2,-1),8),(Controls(2,1),counter_seconds),(Controls(2,0),22-counter_seconds)]
        trajectory=rollout(initial,program,p,initial_controls=current)
        result=evaluate_main_window(trajectory,[target],envelope,window,lambda *args:True)
        counter_examples.append({'opening_seconds':8,'counter_seconds':counter_seconds,
                                 'terminal_state':asdict(trajectory[-1][1]),'window':result})
    report={'synthetic_scenarios':True,'game_inputs_sent':0,'live_validated':False,
            'motion_source':'recorded Schlieffen profile plus sourced propulsion; steering not validated over entire domain',
            'weapon_geometry_source':'local GameParams sectors crosschecked with Ship Tool orientations',
            'readiness_and_clearance_are_synthetic_inputs':True,'cases':rows,'counter_steer_comparison':counter_examples,
            'failed_checks':[{'case':r['case'],'check':k} for r in rows for k,v in r['checks'].items() if not v],
            'limitations':['finite set of 30-second programs; no proof of all feasible maneuvers',
                           'constant-velocity contacts, not robust against all enemy maneuver branches',
                           'horizontal access and recovery are planning conditions, not actual firing readiness',
                           'main opportunity utility weight 0.75 is an uncalibrated preference, not expected damage']}
    (ROOT/'output/maneuver-main-window-evaluation.json').write_text(json.dumps(report,indent=2))
    print(json.dumps({'failed_checks':report['failed_checks'],'game_inputs_sent':0}))


if __name__=='__main__':main()
