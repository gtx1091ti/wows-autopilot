"""Offline sourced flight tables, historical HUD comparison and lead examples."""
import json,sys,time,hashlib
from pathlib import Path
from dataclasses import asdict
from math import sqrt
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.ballistics import Shell,build_table,FlightTable,intercept_shell,intercept_constant_speed
bundle=json.loads((ROOT/'assets/parameters/13699633/PGSB210_Schlieffen.json').read_text())
ammo=bundle['ammunition']['PGPA118_420MM_AP_L_50'];he=bundle['ammunition']['PGPA117_420MM_HE_L_50']
keys=('bulletSpeed','bulletMass','bulletDiametr','bulletAirDrag')
if any(ammo[k]!=he[k] for k in keys):raise ValueError('AP/HE trajectories require separate tables')
shell=Shell(*(ammo[k] for k in keys));maximum=bundle['raw_ship']['A_Artillery']['maxDist']/1000
start=time.perf_counter();rows=build_table(shell,maximum);build_seconds=time.perf_counter()-start
table_report={'build':bundle['build'],'ammo_ids':[ammo['id'],he['id']],'shell':asdict(shell),'max_weapon_range_km':maximum,
              'rows':rows,'time_multiplier_candidates':[2.61,2.75],'launch_height_assumption_m':0,
              'effective_modifiers_applied':False,'live_firing_validated':False,'build_seconds':build_seconds}
(ROOT/'output/schlieffen-main-ballistics.json').write_text(json.dumps(table_report,indent=2))
observations=[]
for name in ('v2-contact.json','v2-visible-enemy.json','north-stopped-endpoint.json'):
    f=json.loads((ROOT/'evidence/telemetry'/name).read_text(encoding='utf-8'))
    a=f['components']['global']['aimAssist'][0]['data']
    observations.append({'source':name,'distance_km':a['distance'],'time_seconds':a['collisionTime']})
with (ROOT/'evidence/telemetry/integrated-combat-frames.jsonl').open(encoding='utf-8') as src:
    for line in src:
        f=json.loads(line)
        if f['sequence']==500:
            a=f['components']['global']['aimAssist'][0]['data'];observations.append({'source':'integrated-combat-frames sequence500',
                       'distance_km':a['distance'],'time_seconds':a['collisionTime']});break
unique=sorted(set((r['distance_km'],r['time_seconds']) for r in observations));comparisons=[];examples=[]
for scale in (2.61,2.75):
    table=FlightTable(rows,scale);differences=[]
    for distance,observed in unique:
        predicted=table.at(distance)['flight_time_game_seconds']
        differences.append({'distance_km':distance,'recorded_time_s':observed,'predicted_time_s':predicted,'error_s':predicted-observed})
    comparisons.append({'time_multiplier':scale,'rmse_seconds':sqrt(sum(d['error_s']**2 for d in differences)/len(differences)),
                        'samples':differences})
    examples.append({'time_multiplier':scale,'target_motion':'20kn crossing at10km, launch delay0.5s; own17kn forward',
                     'solution':intercept_shell((0,0),(0,10),(20*.0026854,0),table,maximum,.5,(0,17*.0026854))})
torpedo=bundle['ammunition']['PGPT041_G7_T1_Asf_C']
torpedo_solution=intercept_constant_speed((0,0),(0,8),(20*.0026854,0),torpedo['speed']*.0026854,torpedo['maxDist']*.03)
history=[]
with (ROOT/'evidence/telemetry/integrated-combat-frames.jsonl').open(encoding='utf-8') as src:
    for line in src:
        f=json.loads(line)
        if 595<=f['sequence']<=600:history.append(f)
        if f['sequence']>=600:break
def map_position(frame,identity):
    xy=frame['components']['visible_entities'][str(identity)]['mapPosition']['position']
    return xy['x']*36,(1-xy['y'])*36
last=history[-1];own_id=last['own_ship']['uiId'];enemy=next(s for s in last['visible_ships'] if s['teamId']!=last['own_ship']['teamId'])
first=history[0];elapsed=last['game_clock']-first['game_clock'];target=map_position(last,enemy['uiId'])
old_target=map_position(first,enemy['uiId']);velocity=tuple((b-a)/elapsed for a,b in zip(old_target,target))
origin=map_position(last,own_id)
historical_solution=intercept_shell(origin,target,velocity,FlightTable(rows,2.75),maximum)
historical={'source':'evidence/telemetry/integrated-combat-frames.jsonl','source_sequences':[f['sequence'] for f in history],
            'source_utc':last['utc'],'target_id':enemy['uiId'],'velocity_km_s':velocity,'velocity_interval_seconds':elapsed,
            'origin':'own ship center, not a verified muzzle origin','solution':historical_solution,
            'historical_replay_only':True,'does_not_validate_a_hit':True}
report={'source_ammo':'local GameParams for build '+bundle['build'],'game_inputs_sent':0,
        'table_build_seconds':build_seconds,'table_rows':len(rows),'historical_observations':observations,
        'unique_range_time_pairs':len(unique),'compression_comparison':comparisons,'shell_intercept_examples':examples,
        'historical_target_intercept':historical,
        'torpedo_example':{'target_motion':'20kn crossing at8km','speed_knots_from_resource':torpedo['speed'],
                           'max_range_km':torpedo['maxDist']*.03,'solution':torpedo_solution},
        'not_validated':['long-range time compression','HUD range origin versus muzzle/camera/ship-center origin',
                         'muzzle and target height corrections','inheritance of launch-ship velocity',
                         'terrain collision/visual flattening mapping','torpedo arming and launch tube state',
                         'target maneuver uncertainty and dispersion'],
        'weapon_release_authorized':False,'live_firing_validated':False}
(ROOT/'output/ballistic-design-evaluation.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
