"""Historical telemetry -> per-module geometry and maneuver-aware preparation.

No game API calls, input backend, or live freshness substitution is used.
"""
import json,sys
from pathlib import Path
from math import atan2,degrees,hypot
from types import SimpleNamespace
from dataclasses import asdict
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.ballistics import FlightTable
from wows_autopilot.enemy_hypotheses import EnemyBounds,BRANCHES,predict
from wows_autopilot.path_intercept import TargetPath,intercept_path,summarize_aim_region
from wows_autopilot.weapon_orders import Target,Opportunity,plan_weapon_orders,choose_view_task

history=[]
with (ROOT/'evidence/telemetry/integrated-combat-frames.jsonl').open(encoding='utf-8') as src:
    for line in src:
        f=json.loads(line)
        if 595<=f['sequence']<=600:history.append(f)
        if f['sequence']>=600:break
first,last=history[0],history[-1];elapsed=last['game_clock']-first['game_clock']
own=last['own_ship'];enemy=next(s for s in last['visible_ships'] if s['teamId']!=own['teamId'])
def position(frame,identity):
    p=frame['components']['visible_entities'][str(identity)]['mapPosition']['position']
    return p['x']*36,(1-p['y'])*36
origin=position(last,own['uiId']);target=position(last,enemy['uiId']);old=position(first,enemy['uiId'])
velocity=tuple((b-a)/elapsed for a,b in zip(old,target));old_own=position(first,own['uiId'])
own_velocity=tuple((b-a)/elapsed for a,b in zip(old_own,origin));own_heading=degrees(atan2(*own_velocity))
contact={'id':enemy['uiId'],'kind':enemy['subtype'],'x':target[0],'north':target[1],'vx':velocity[0],'vn':velocity[1]}
bounds=EnemyBounds(30*.0026854,.0015,.002,2,.25,'explicit hypothetical BB maneuver bounds; not a measured enemy control limit')
own_future=[(i*.25,SimpleNamespace(x=origin[0]+own_velocity[0]*i*.25,north=origin[1]+own_velocity[1]*i*.25,
                                  heading_deg=own_heading,speed_knots=hypot(*own_velocity)/.0026854)) for i in range(1,481)]
paths={}
for branch in BRANCHES:
    result=predict(contact,own_future,branch,bounds)
    paths[branch]=TargetPath([(0,*target)]+[(p['time'],p['x'],p['north']) for p in result['path']])
tables=json.loads((ROOT/'output/schlieffen-main-ballistics.json').read_text());unit=last['world_units']['native_unit_meters']/1000
module_results=[]
for index,module in enumerate(own['artillery_modules']):
    p=module['position'];module_origin=(origin[0]+(p['x']-own['position']['x'])*unit,
                                      origin[1]+(p['z']-own['position']['z'])*unit)
    solutions=[]
    for scale in (2.61,2.75):
        table=FlightTable(tables['rows'],scale)
        for branch,path in paths.items():
            solution=intercept_path(module_origin,path,lambda r:table.at(r)['flight_time_game_seconds'],tables['max_weapon_range_km'])
            solutions.append({'branch':branch,'time_multiplier':scale,'solution':solution})
    module_results.append({'observation_index':index,'module_position_source':'Ship.getArtilleryModulesState.position',
                           'module_origin_km':module_origin,'module_height_m':p['y']*unit*1000,
                           'exact_muzzle_origin_verified':False,'stable_mount_identity_verified':False,
                           'module_hp':module['currentHP'],'reload_ready':None,
                           'aim_region':summarize_aim_region(solutions),'solutions':solutions})
bundle=json.loads((ROOT/'assets/parameters/13699633/PGSB210_Schlieffen.json').read_text())
torpedo=bundle['ammunition']['PGPT041_G7_T1_Asf_C'];speed=torpedo['speed']*.0026854;torpedo_solutions=[]
for branch,path in paths.items():
    torpedo_solutions.append({'branch':branch,'solution':intercept_path(origin,path,lambda r:r/speed,torpedo['maxDist']*.03)})
context=last['session']+'/'+str(last['battle_serial']);clock=last['game_clock'];sequence=last['sequence']
hp=last['components']['visible_entities'][str(enemy['uiId'])]['health']
target_state=Target(enemy['uiId'],enemy['subtype'],hypot(target[0]-origin[0],target[1]-origin[1]),hp['value']/hp['max'])
opportunities=[Opportunity('main',enemy['uiId'],sequence,context,clock+1,clock,'historical geometry/ballistic replay; preparation only',
                          in_range=True if any(s['solution'] for m in module_results for s in m['solutions']) else None,
                          solution_id='historical-main-'+str(sequence),firing_solution_valid=None),
               Opportunity('torpedoes',enemy['uiId'],sequence,context,clock+1,clock,'historical maneuver-branch torpedo geometry; preparation only',
                           in_range=True if any(s['solution'] for s in torpedo_solutions) else None,
                           solution_id='historical-torpedo-'+str(sequence),ammo_id=torpedo['id'],firing_solution_valid=None)]
locked=enemy['uiId'] if last['components']['visible_entities'][str(enemy['uiId'])]['target']['atbaPriorityTarget'] else None
orders=plan_weapon_orders([target_state],opportunities,context,sequence,clock,locked_secondary=locked)
report={'source':'historical integrated-combat-frames.jsonl sequences595..600','source_utc':last['utc'],
        'game_inputs_sent':0,'historical_replay_only':True,'target_id':enemy['uiId'],'target_velocity_km_s':velocity,
        'enemy_bounds':asdict(bounds),'own_future_motion_used_only_for_enemy_behavior_hypotheses':True,
        'projectile_solver_accepts_own_velocity_after_release':False,'artillery_modules':module_results,
        'torpedo_aim_region':summarize_aim_region(torpedo_solutions),'torpedo_solutions':torpedo_solutions,
        'orders':[asdict(o) for o in orders],'view_task':choose_view_task(orders,[target_state],clock),
        'unresolved':['selected main ammunition ID is not present in archived probe data',
                      'module damage state is not reload readiness','module position is not a verified muzzle position',
                      'module height is recorded but this table still assumes sea-level launch',
                      'target aim region, dispersion, armor and terrain clearance not validated'],
        'weapon_release_authorized':False}
(ROOT/'output/historical-fire-preparation.json').write_text(json.dumps(report,indent=2))
print(json.dumps({'module_regions':[m['aim_region'] for m in module_results],
                  'torpedo_region':report['torpedo_aim_region'],'orders':report['orders'],'game_inputs_sent':0},indent=2))
