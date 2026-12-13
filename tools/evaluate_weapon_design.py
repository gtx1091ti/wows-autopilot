"""Reviewable synthetic examples of independent weapon orders; no game access."""
import json,sys
from pathlib import Path
from dataclasses import asdict,replace
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.weapon_orders import Target,Opportunity,plan_weapon_orders,choose_view_task,check_release

targets=[Target(1,'Destroyer',5,.2,urgent_torpedo_threat=True,threat_deadline_seconds=10),
         Target(2,'Battleship',11,.7),Target(3,'Battleship',7,.9)]
base=dict(source_frame=100,context='synthetic-battle',observed_at=1000,expires_at=1001,
          estimate_source='synthetic design fixture, not a measured damage prediction',
          in_range=True,line_of_fire_clear=True,mounts_ready=True,firing_solution_valid=True,
          ammo_id=42,mount_ids=(1,2))
opportunities=[Opportunity('secondary',1,**base,solution_id='secondary-A',disable_time_upper_seconds=6),
               Opportunity('main',1,**base,solution_id='main-A',damage_lower_bound=2000),
               Opportunity('main',2,**base,solution_id='main-B',damage_lower_bound=8000),
               Opportunity('torpedoes',3,**base,solution_id='torpedo-C',damage_lower_bound=10000,friendly_path_clear=True)]
cases=[
 ('independent_targets',opportunities,targets,None,True),
 ('secondary_priority_already_confirmed',opportunities,targets,1,True),
 ('secondary_completion_unknown',[replace(o,disable_time_upper_seconds=None) if o.weapon=='secondary' else o for o in opportunities],targets,None,True),
 ('torpedo_friendly_path_unknown',[replace(o,friendly_path_clear=None) if o.weapon=='torpedoes' else o for o in opportunities],targets,1,True),
 ('maneuver_not_approved',[replace(o,maneuver_required=True,maneuver_approved=None) if o.weapon=='main' else o for o in opportunities],targets,1,True),
 ('alignment_pending',opportunities,targets,1,False),
 ('future_fire_window',[replace(o,window_start_at=1000.8) if o.weapon=='main' else o for o in opportunities],targets,1,True),
 ('target_no_longer_spotted',opportunities,[replace(t,visible=False) if t.id==2 else t for t in targets],1,True),
 ('stale_opportunity_frame',[replace(o,source_frame=99) for o in opportunities],targets,1,True),
]
results=[]
for name,ops,ts,locked,aligned in cases:
    orders=plan_weapon_orders(ts,ops,'synthetic-battle',100,1000,locked_secondary=locked)
    release_checks=[]
    for order in orders:
        if order.weapon=='secondary' or order.target_id is None:continue
        op=next((o for o in ops if o.weapon==order.weapon and o.target_id==order.target_id),None)
        target=next(t for t in ts if t.id==order.target_id)
        if op:release_checks.append({'weapon':order.weapon,**check_release(order,op,target,'synthetic-battle',100,1000,aligned,42,(1,2))})
    result={'case':name,'orders':[asdict(o) for o in orders],'next_view_task':choose_view_task(orders,ts,1000),
            'release_checks':release_checks}
    results.append(result)
    print(json.dumps({'case':name,'targets':{o.weapon:o.target_id for o in orders},
                      'actions':{o.weapon:o.action for o in orders},'view':result['next_view_task']}),flush=True)
report={'purpose':'offline design validation of independent targeting and execution guards','synthetic_cases':True,
        'target_labels':{'1':'urgent destroyer A','2':'main-battery opportunity B','3':'torpedo opportunity C'},
        'game_inputs_sent':0,'runtime_integration_complete':False,'live_verified':False,
        'limitations':['damage and completion-time estimates are fixtures, not a working damage model',
                       'live per-mount readiness and ammunition alignment still require an adapter',
                       'movement approval must come from the global trajectory/risk evaluator'],
        'cases':results}
(ROOT/'output/weapon-order-design.json').write_text(json.dumps(report,indent=2))
