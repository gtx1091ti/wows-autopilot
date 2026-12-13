"""Compile sourced propulsion using our ship's observed equipment only."""
import json,re,sys
from pathlib import Path
from dataclasses import asdict,replace
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.gameparams import decode_parameters,plain,ParameterRecord
from wows_autopilot.ship_motion_inputs import ShipMotionInputs
from wows_autopilot.control_rollout import MotionParameters
source=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe/snapshot.json')
frame=json.loads(source.read_text(encoding='utf8'));own=frame['own_ship'];loadout=own['loadout']
age=(datetime.now(timezone.utc)-datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)).total_seconds()
if not frame['battle_started'] or not 0<=age<2:raise ValueError('fresh own-ship data required')
params=decode_parameters((ROOT/'assets/parameters/13699633/GameParams.pickle').read_bytes())
index={getattr(v,'id',None):k for k,v in params.items()}
ship_name=index[own['parameter_binding']['parameter_id']];ship=plain(params[ship_name])
if ship_name!='PGSB210_Schlieffen':raise ValueError('steering validation is Schlieffen-specific')
resolved=[];modifiers={}
for item in loadout['modernizations']:
    match=re.fullmatch(r'url:../modernization_icons/icon_modernization_(PCM\w+)\.png',item['iconPath'])
    if not match or match[1] not in params:raise ValueError('unresolved upgrade icon')
    name=match[1];data=plain(params[name])
    if data['typeinfo']['type']!='Modernization':raise ValueError('upgrade identity mismatch')
    resolved.append({'kind':'modernization','name':name,'id':data['id'],'source':item['iconPath'],'modifiers':data['modifiers']})
for item in loadout['signals']:
    if item is None:continue
    name=index[item['id']];data=plain(params[name])
    if not item['iconPath'].endswith('/'+name+'.png'):raise ValueError('signal id/icon mismatch')
    resolved.append({'kind':'signal','name':name,'id':data['id'],'source':'own Ship.getSignals id','modifiers':data['modifiers']})
learned=[s['name'] for row in loadout['commander_skills'] for s in row if s['isLearned']]
# Current seven learned skills have no propulsion or rudder modifiers. Unknown
# skills require explicit resolution rather than silently being treated as inert.
known={'he_fire_probability','he_penetration','atba_range','armament_reload_aa_damage',
       'atba_accuracy','consumables_crashcrew_regencrew_upgrade','defence_fire_probability'}
if set(learned)-known:raise ValueError('unresolved learned skill effects: '+repr(set(learned)-known))
keys={'speedCoef','engineForwardUpTime','engineBackwardUpTime','engineForwardForsagePower',
      'engineBackwardForsagePower','engineForwardForsageMaxSpeed','engineBackwardForsageMaxSpeed','SGRudderTime'}
for entry in resolved:
    for key,value in entry['modifiers'].items():
        if key in keys:
            if not isinstance(value,(float,int)) or value<=0:raise ValueError('unsupported motion modifier')
            modifiers[key]=modifiers.get(key,1)*value
inputs=ShipMotionInputs.from_components(ship['A_Hull'],ship['A_Engine'],modifiers)
propulsion=inputs.propulsion
steering=json.loads((ROOT/'output/extended-motion-fit.json').read_text())['parameters']
actuator=inputs.actuator
motion=replace(MotionParameters(**steering),propulsion=propulsion,km_per_second_per_knot=.0026854,
               full_rudder_speed_loss=.25,turning_radius_km=inputs.turning_radius_km,
               rudder_rate_per_second=actuator['rudder_rate_per_second'],max_rudder_angle_deg=actuator['max_rudder_angle_deg'])
report={'parameters':asdict(motion),'ship_parameter':ship_name,'ship_parameter_id':own['parameter_binding']['parameter_id'],
        'build':frame['game_version'].split(',')[-1],
        'loadout_verified_utc':frame['utc'],'loadout_source':'own ship ModsAPI public equipment data',
        'resolved_equipment':resolved,'learned_skills':learned,'motion_modifiers':modifiers,
        'propulsion_source':'WoWs ShipBuilder 538e63027a55f0d08212d985e62220043f44fe61',
        'turn_drag_source':'quadratic drag extension using 0.75 battleship steady-turn speed approximation',
        'rudder_actuator':actuator,'hull_resource_values':inputs.hull_resource_values,
        'remaining_empirical_terms':['yaw lag','partial-rudder exponent','course lag','turn drag response'],
        'full_combat_verified':False}
(ROOT/'output/live-motion-profile.json').write_text(json.dumps(report,indent=2))
print(json.dumps({k:v for k,v in report.items() if k not in ('resolved_equipment','parameters')},indent=2))
