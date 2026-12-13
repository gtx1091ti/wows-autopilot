"""Model-in-the-loop repeated planning, not a live shot or motion validation."""
import json,sys,time
from pathlib import Path
from dataclasses import asdict
from math import sin,cos,radians,atan2,degrees
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionParameters,MotionState,Controls,ControlRolloutPlanner,step
from wows_autopilot.firing_arcs import FiringEnvelope,compile_envelope
from wows_autopilot.maneuver_fire_window import MainFireWindow
from wows_autopilot.maneuver_continuity import ManeuverContinuity,MainShotEvidence
from wows_autopilot.engagement import angle_off_axis
from wows_autopilot.contact_memory import ContactMemory


def simulate(name,p,envelope,target_vx=0,cancel_at=None):
    planner=ControlRolloutPlanner(p,envelope)
    state=MotionState(0,0,0,17.05,0,0,p.propulsion.power_forward*.25,2,False);current=Controls(2,0)
    window=MainFireWindow('B','model-loop',42,2,16,30,18,'synthetic main-ready assumption',True)
    session=ManeuverContinuity('synthetic',0,window)
    memory=ContactMemory()
    enemy_x=10*sin(radians(25));enemy_n=10*cos(radians(25));shot_at=None;access_start=None;pending_shot=False
    rows=[];timings=[];max_exposure=0
    for tick in range(30):
        now=float(tick);frame=tick+1;cancelled=cancel_at is not None and now>=cancel_at
        # Lost spotting cancels the attack, but does not erase the last-known
        # battleship threat. This supplied proxy is a hypothesis, not fresh data.
        current_contacts=[] if cancelled else [{'id':'B','kind':'Battleship','x':enemy_x+target_vx*now,'north':enemy_n,
                   'vx':target_vx,'vn':0,'velocity_known':True,'torpedo_capable':False,'line_of_fire_known_clear':True}]
        contacts=memory.update('synthetic',frame,now,current_contacts)
        shot=MainShotEvidence('synthetic',frame,now,'B',42,'synthetic-shot','model-only discharge fixture') if pending_shot else None
        pending_shot=False
        request=session.observe('synthetic',frame,now,shot=shot,cancel_attack=cancelled)
        started=time.perf_counter()
        decision=planner.decide(state,current,(0,10),contacts,main_window=request,
                                fire_path_clear=lambda *args:True,continuation_program=session.remaining(now))
        timings.append(time.perf_counter()-started);session.remember(decision,now)
        rows.append({'time':now,'state':asdict(state),'current_controls':asdict(current),
                     'requested_control':decision['control'],'window':asdict(request),'session':session.describe(),
                     'score':decision['score'],'candidate_count':decision['candidate_count'],
                     'main_fire_window':decision['engagement']['main_fire_window']})
        desired=Controls(**decision['control'])
        for offset in (0.,.25,.5,.75):
            if now+offset>=.5 and offset in (0.,.5):
                if current.telegraph!=desired.telegraph:current=Controls(current.telegraph+(1 if desired.telegraph>current.telegraph else -1),current.rudder)
                elif current.rudder!=desired.rudder:current=Controls(current.telegraph,current.rudder+(1 if desired.rudder>current.rudder else -1))
            state=step(state,current,p,.25);clock=now+offset+.25
            bearing=degrees(atan2(enemy_x+target_vx*clock-state.x,enemy_n-state.north))
            max_exposure=max(max_exposure,angle_off_axis(bearing,state.heading_deg))
            # This is a synthetic main-discharge fixture based only on modeled
            # access. It never goes to an input backend or claims a real hit.
            can_shoot=(not cancelled and shot_at is None and not session.recovery_only and 2<=clock<=16 and
                       envelope.at(bearing-state.heading_deg)['main']==1)
            if can_shoot:
                if access_start is None:access_start=clock
                if clock-access_start>=1:shot_at=clock;pending_shot=True
            else:access_start=None
    final_bearing=degrees(atan2(enemy_x+target_vx*30-state.x,enemy_n-state.north))
    final_angle=angle_off_axis(final_bearing,state.heading_deg)
    settled=abs(state.rudder_fraction)<.05 and abs(state.yaw_rate_deg_s)<.3
    checks={'deadlines_never_extended':all(r['session']['fire_closes_at']==16 and r['session']['recover_by']==30 for r in rows),
            'no_fire_window_after_consumption':all(not r['window']['seek_fire'] for r in rows if r['session']['confirmed_shot_id']),
            'terminal_steering_settled':settled,'terminal_angle_preference':final_angle<=30,
            'synthetic_shot_expected':shot_at is not None if cancel_at is None else shot_at is None}
    result={'case':name,'target_vx_km_s':target_vx,'cancel_at':cancel_at,'synthetic_shot_at':shot_at,
            'terminal_state':asdict(state),'terminal_angle_to_original_target_degrees':final_angle,
            'maximum_angle_to_original_target_degrees':max_exposure,'checks':checks,'rows':rows,
            'planning_seconds':{'mean':sum(timings)/len(timings),'max':max(timings)}}
    print(json.dumps({k:v for k,v in result.items() if k!='rows'}),flush=True)
    return result


def main():
    p=MotionParameters(**json.loads((ROOT/'output/live-motion-profile.json').read_text())['parameters'])
    bundle=json.loads((ROOT/'assets/parameters/13699633/PGSB210_Schlieffen.json').read_text())
    ref=json.loads((ROOT/'output/shiptool-schlieffen-reference.json').read_text())['ships'][0]
    envelope=FiringEnvelope(compile_envelope(bundle,ref))
    cases=[simulate('stationary',p,envelope),simulate('crossing',p,envelope,.05),simulate('target_lost',p,envelope,cancel_at=6)]
    report={'model_in_the_loop_only':True,'live_validated':False,'game_inputs_sent':0,'replan_period_s':1,
            'input_confirmation_period_s':.5,'cases':cases,
            'failed_checks':[{'case':c['case'],'check':k} for c in cases for k,v in c['checks'].items() if not v],
            'limitations':['plant and planner share motion equations; this validates scheduling, not independent model accuracy',
                           'shot confirmation is synthetic; no per-mount shot decoder or game firing is attached',
                           'no unmodeled actuator delays, measurement noise or unexpected enemy turns in these cases',
                           'last-seen regions use ContactMemory with provisional speed/position bounds, not validated reachability',
                           'expiry returns control to global recovery logic; time alone does not prove recovery']}
    (ROOT/'output/maneuver-continuity-evaluation.json').write_text(json.dumps(report,indent=2))
    print(json.dumps({'failed_checks':report['failed_checks'],'game_inputs_sent':0}))


if __name__=='__main__':main()
