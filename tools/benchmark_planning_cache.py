"""Compare identical current policy with/without per-decision caching offline."""
import hashlib,json,sys,time
from pathlib import Path
from statistics import median
from math import sin,cos,radians
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionParameters,MotionState,Controls,ControlRolloutPlanner
from wows_autopilot.firing_arcs import FiringEnvelope,compile_envelope
from wows_autopilot.maneuver_fire_window import MainFireWindow


def main():
    params=MotionParameters(**json.loads((ROOT/'output/live-motion-profile.json').read_text())['parameters'])
    bundle=json.loads((ROOT/'assets/parameters/13699633/PGSB210_Schlieffen.json').read_text())
    reference=json.loads((ROOT/'output/shiptool-schlieffen-reference.json').read_text())['ships'][0]
    envelope=FiringEnvelope(compile_envelope(bundle,reference))
    old=ControlRolloutPlanner(params,envelope,cache_motion=False);new=ControlRolloutPlanner(params,envelope)
    initial=MotionState(0,0,0,17.05,0,0,params.propulsion.power_forward*.25,2,False);current=Controls(2,0)
    target={'id':'B','kind':'Battleship','x':10*sin(radians(25)),'north':10*cos(radians(25)),
            'vx':0,'vn':0,'velocity_known':True,'torpedo_capable':False,'line_of_fire_known_clear':True}
    request=MainFireWindow('B','benchmark',42,2,16,30,18,'synthetic readiness fixture',True)
    cases=[('main_window',dict(contacts=[target],main_window=request,fire_path_clear=lambda *args:True)),
           ('crossing_main_window',dict(contacts=[dict(target,vx=.05)],main_window=request,fire_path_clear=lambda *args:True)),
           ('crossfire',dict(contacts=[target,dict(target,id='C',x=8,north=0)])),
           ('island',dict(blocked=lambda x,n:-.3<=x<=.3 and .8<=n<=2.5)),
           ('torpedo_spread',dict(contacts=[target],torpedoes=[{'x':x,'north':4,'vx':0,'vn':-.15,'velocity_known':True,'uncertainty_km':.05} for x in (-.2,0,.2)])),
           ('unavoidable_collision',dict(blocked=lambda x,n:x*x+n*n>.15**2))]
    results=[]
    for name,args in cases:
        timings={'reference':[],'cached':[]};last={}
        for repeat in range(2):
            for label,planner in ([('reference',old),('cached',new)] if repeat==0 else [('cached',new),('reference',old)]):
                started=time.perf_counter();decision=planner.decide(initial,current,(0,10),**args)
                timings[label].append(time.perf_counter()-started);last[label]=decision
            comparable=dict(last['cached']);comparable.pop('planning_work')
            reference_decision=dict(last['reference']);reference_decision.pop('planning_work')
            if comparable!=reference_decision:raise AssertionError('decision output changed: '+name)
        result={'case':name,'all_decision_fields_identical':True,'candidate_count':last['cached']['candidate_count'],
                'seconds':timings,'median_reference_s':median(timings['reference']),'median_cached_s':median(timings['cached']),
                'planning_work':last['cached']['planning_work']}
        result['speedup']=result['median_reference_s']/result['median_cached_s'];results.append(result)
        print(json.dumps({k:v for k,v in result.items() if k not in ('planning_work','seconds')},indent=2),flush=True)
    report={'reference':'current planner policy with cache_motion=False',
            'reference_source_sha256':hashlib.sha256((ROOT/'wows_autopilot/control_rollout.py').read_bytes()).hexdigest(),
            'optimized_source_sha256':hashlib.sha256((ROOT/'wows_autopilot/control_rollout.py').read_bytes()).hexdigest(),
            'cases':results,'synthetic_scenarios':True,'game_inputs_sent':0,'live_validation':False,
            'cache_contract':{'scope':'one decide call','max_entries_per_cache':65536,
                              'key_rounding':False,'integration_timestep_changed':False,'candidate_count_reduced':False},
            'limitations':['timing includes Python planning only, not telemetry, game UI or input feedback',
                           'tested scenario population is bounded; no worst-case latency guarantee',
                           'motion/enemy/terrain model limitations are unchanged by caching']}
    (ROOT/'output/planning-cache-benchmark.json').write_text(json.dumps(report,indent=2))


if __name__=='__main__':main()
