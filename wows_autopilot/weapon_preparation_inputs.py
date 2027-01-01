"""Convert observed combat state into preparation requests, without invented clearance."""
from .client_data import profile as client_profile
from .weapon_orders import Target,Opportunity
from .weapon_ui import decode_main_ui
from .world_state import number,component_rows


def observed_preparation_inputs(world,frame,assessment,focus_id,schema):
    own=next(s for s in world.ships if s.own)
    threats={r['entity_id']:r for r in assessment['enemies']};targets=[]
    for ship in world.ships:
        if ship.own or ship.team_id==own.team_id or not ship.alive or not number(ship.distance_km):continue
        threat=threats.get(ship.entity_id,{})
        urgent=(ship.kind in ('Destroyer','Cruiser','Submarine') and ship.distance_km<=6 and
                threat.get('torpedo_threat')!='not_in_catalog_configuration')
        targets.append(Target(ship.entity_id,ship.kind,ship.distance_km,
            ship.hp/ship.max_hp if number(ship.hp) and ship.max_hp else 1.,urgent_torpedo_threat=urgent))
    opportunities=[]
    ammo=(frame.get('own_ship') or {}).get('fire_control',{}).get('selected_ammo_ids',{}).get('main')
    if focus_id in {t.id for t in targets} and type(ammo) is int and ammo>0:
        ui=decode_main_ui(frame,schema);ready=tuple(ui.get('ready_ui_gun_ids',[]))
        height={};info=component_rows(frame,'battleInfo')
        if (len(info)==1 and info[0].get('scenario')=='ST_Test' and info[0].get('battleType')=='TrainingBattle' and
            str(frame.get('game_version','')).split(',')[-1]==client_profile.build() and ammo==4171219760 and
            frame['own_ship'].get('parameter_binding',{}).get('parameter_id')==4074714928):
            height={'aim_height_native':0.,'aim_reference_id':'target_center_at_observed_sea_plane',
                    'aim_height_source':'manual ST_Test water queries observed native Y=0; chosen waterline reference, not a verified hull intersection'}
        opportunities.append(Opportunity('main',focus_id,world.sequence,world.source_session+'/'+str(world.battle_serial),
            world.game_clock+1.5,world.game_clock,'current global focus + observed own ammo/UI readiness; preparation only',
            mounts_ready=bool(ready) if ui['state']=='decoded_ui_observation' else None,
            ammo_id=ammo,mount_ids=ready,**height))
    return targets,opportunities
