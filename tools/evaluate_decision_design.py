"""Offline decision design experiments. Never imports or calls an input backend."""
import json,sys,time
from pathlib import Path
from dataclasses import replace,asdict
from math import hypot,sin,cos,radians
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionParameters,MotionState,Controls,ControlRolloutPlanner,rollout
from wows_autopilot.firing_arcs import compile_envelope,FiringEnvelope
from wows_autopilot.engagement import evaluate_trajectory

profile=json.loads((ROOT/'output/live-motion-profile.json').read_text())
p=MotionParameters(**profile['parameters'])
bundle=json.loads((ROOT/'assets/parameters/13699633/PGSB210_Schlieffen.json').read_text())
reference=json.loads((ROOT/'output/shiptool-schlieffen-reference.json').read_text())['ships'][0]
envelope=FiringEnvelope(compile_envelope(bundle,reference))
def contact(identity,kind,bearing,distance,speed=0,course=0,clear=True):
    return {'id':identity,'kind':kind,'x':sin(radians(bearing))*distance,'north':cos(radians(bearing))*distance,
            'vx':sin(radians(course))*speed*.0026854,'vn':cos(radians(course))*speed*.0026854,
            'torpedo_capable':kind!='Battleship','line_of_fire_known_clear':clear}
def ship(speed=17.05,heading=0,gear=2):
    return MotionState(0,0,heading,speed,0,0,p.propulsion.power_forward*(gear/4)**2,gear,False)

scenarios=[
 {'id':'single_bb','label':'单舰迎面接近','initial':ship(),'current':Controls(2,0),
  'contacts':[contact('A','Battleship',25,10,20,180)],'expect':['admissible','known_output']},
 {'id':'crossing_bb','label':'敌舰横向运动','initial':ship(),'current':Controls(2,0),
  'contacts':[contact('A','Battleship',25,10,25,90)],'expect':['admissible','known_output']},
 {'id':'crossfire','label':'双战列舰交叉火力','initial':ship(17.05,45),'current':Controls(2,0),
  'contacts':[contact('A','Battleship',0,8),contact('B','Battleship',90,8)],'expect':['withdraw','no_narrow_heading']},
 {'id':'near_dd','label':'近身鱼雷舰并有战列舰掩护','initial':ship(25.575,0,3),'current':Controls(3,0),
  'contacts':[contact('D','Destroyer',5,4.5,25,180),contact('B','Battleship',25,11)],'expect':['admissible']},
 {'id':'torpedo_spread','label':'迎面鱼雷束','initial':ship(),'current':Controls(2,0),
  'contacts':[contact('A','Battleship',25,10)],
  'torpedoes':[{'x':x,'north':4,'vx':0,'vn':-.15,'velocity_known':True,'uncertainty_km':.05} for x in (-.2,0,.2)],
  'expect':['avoid_torpedoes_or_declare_no_candidate']},
 {'id':'island_ahead','label':'高速接近岛屿','initial':ship(25.575,0,3),'current':Controls(3,0),
  'contacts':[],'obstacle':{'rectangle':[-.3,.8,.3,2.5]},'expect':['avoid_collision_or_declare_no_candidate']},
 {'id':'no_exit','label':'当前位置已无完整退出方案','initial':ship(25.575,0,3),'current':Controls(3,0),
  'contacts':[],'obstacle':{'outside_radius':.15},'expect':['no_admissible','brake_if_collision_unavoidable']},
 {'id':'unknown_occlusion','label':'弹道遮挡未知','initial':ship(),'current':Controls(2,0),
  'contacts':[contact('A','Battleship',25,10,clear=None)],'expect':['no_output_credit']},
 {'id':'rectangular_border','label':'矩形地图边界','initial':ship(25.575,90,3),'current':Controls(3,0),
  'contacts':[],'bounds':[-49,-15,1,15],'objective':[5,0],'expect':['avoid_collision_or_declare_no_candidate']},
 {'id':'rudder_failed','label':'舵机失效时的鱼雷威胁','initial':ship(),'current':Controls(2,0),
  'contacts':[],'rudder_failed':True,
  'torpedoes':[{'x':x,'north':2,'vx':0,'vn':-.15,'velocity_known':True,'uncertainty_km':.05} for x in (-.2,0,.2)],
  'expect':['avoid_torpedoes_or_declare_no_candidate']},
]

def blocker(case):
    def blocked(x,n):
        bounds=case.get('bounds',[-24,-24,24,24])
        if not bounds[0]<x<bounds[2] or not bounds[1]<n<bounds[3]:return True
        obstacle=case.get('obstacle',{})
        if 'rectangle' in obstacle:
            a,b,c,d=obstacle['rectangle']
            if a<=x<=c and b<=n<=d:return True
        if 'outside_radius' in obstacle and hypot(x,n)>obstacle['outside_radius']:return True
        return False
    return blocked

results=[]
for case in scenarios:
    model=replace(p,rudder_rate_per_second=0) if case.get('rudder_failed') else p
    started=time.perf_counter()
    d=ControlRolloutPlanner(model,envelope).decide(case['initial'],case['current'],case.get('objective',(0,10)),
             case['contacts'],blocker(case),torpedoes=case.get('torpedoes',()))
    duration=time.perf_counter()-started
    trajectory=rollout(case['initial'],[(Controls(**v['controls']),v['seconds']) for v in d['program']],model,initial_controls=case['current'])
    held=rollout(case['initial'],[(case['current'],30)],model,initial_controls=case['current'])
    closest=lambda states: min((hypot(s.x-c['x']-c.get('vx',0)*t,s.north-c['north']-c.get('vn',0)*t)
                               for t,s in states for c in case['contacts']),default=None)
    checks={}
    for expected in case['expect']:
        if expected=='admissible':ok=d['outcome']=='admissible_candidate'
        elif expected=='known_output':ok=d['engagement']['secondary_nominal_access_fraction']>0
        elif expected=='withdraw':ok=d['tactical_mode']=='withdraw_from_crossfire'
        elif expected=='no_narrow_heading':ok=d['defensive_orientation_count']==0
        elif expected=='no_admissible':ok=d['admissible_candidate_count']==0
        elif expected=='brake_if_collision_unavoidable':ok=d['control']['telegraph']<=0 and d['tactical_mode']=='emergency_deceleration'
        elif expected=='no_output_credit':ok=d['engagement']['secondary_nominal_access_fraction']==0
        elif expected=='avoid_torpedoes_or_declare_no_candidate':ok=d['risks']['torpedo']==0 or d['outcome']=='no_admissible_candidate'
        else:ok=d['risks']['terrain_or_ship']==0 or d['outcome']=='no_admissible_candidate'
        checks[expected]=bool(ok)
    result={'id':case['id'],'label':case['label'],'decision':d,'checks':checks,'planning_seconds':duration,
            'closest_contact_km':closest(trajectory),'holding_controls_closest_contact_km':closest(held),
            'initial':asdict(case['initial']),'contacts':case['contacts'],'torpedoes':case.get('torpedoes',[]),
            'bounds':case.get('bounds',[-24,-24,24,24]),'obstacle':case.get('obstacle'),
            'trajectory':[{'time':t,**asdict(s)} for t,s in trajectory]}
    results.append(result)
    print(json.dumps({'case':case['id'],'mode':d['tactical_mode'],'control':d['control'],'outcome':d['outcome'],'checks':checks,
                      'seconds':round(duration,3)}),flush=True)
report={'purpose':'decision-layer design evaluation; not live navigation approval','game_inputs_sent':0,
        'synthetic_scenarios':True,'ship_response_source':'recorded Schlieffen profile and sourced propulsion',
        'firing_geometry_source':'local GameParams sectors plus Ship Tool orientations',
        'failed_expectations':[{'case':r['id'],'check':k} for r in results for k,v in r['checks'].items() if not v],
        'remaining_design_gaps':['enemy maneuver uncertainty branches','armor plate and overmatch damage model',
            'per-mount readiness and enemy firing windows','true retreat viability beyond finite horizon',
            'consequence comparison when collision and torpedo constraints conflict','distinct targets per weapon system'],
        'results':results}
(ROOT/'output/decision-design-scenarios.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'cases':len(results),'failed_expectations':report['failed_expectations'],'game_inputs_sent':0}))
