"""Manual combat instructions. Never derive charge from hits or elapsed time."""
from .client_data import profile as client_profile
from math import atan2, degrees
from .consumable_keys import INSTRUCTION_COMMAND
from .firing_arcs import available
from .fleet_weapons import battery, own_id
from .ship_identity import supported_ship
from .world_state import number

# Native shared_constants.unbound, Battle.RAGE_MODE_STATE (build 13699633).
CHARGED, ACTIVE = 2, 3
INSTRUCTION = 'combat_instruction'


def spec(parameter):
    return battery(parameter)['instruction'] if supported_ship(parameter) else None


def observe_meter(frame):
    """Two independent rows share the *vehicle* id, not the UI entity id."""
    own=frame.get('own_ship') or {}
    config=spec(own_id(frame))
    slot=own.get(INSTRUCTION)
    vehicle=(own.get('status') or {}).get('vehicle_id')
    if not config or not isinstance(slot,dict) or not isinstance(slot.get('meter'),dict):
        return None
    meter=slot['meter']
    state=meter.get('state')
    progress=meter.get('currentProgress')
    name=config['rageModeName']
    if (str(frame.get('game_version','')).split(',')[-1].strip()!=client_profile.build() or
            any(type(v) is not int or v<=0 for v in (vehicle,slot.get('owner_id'),meter.get('ownerId'),
                slot.get('slot_entity_id'),slot.get('state_entity_id'))) or
            vehicle!=slot['owner_id'] or vehicle!=meter['ownerId'] or
            slot.get('name')!=name or meter.get('name')!=name or slot.get('auto') is not False or
            slot.get('cmd_name')!=INSTRUCTION_COMMAND or config['isAutoUsage'] is not False or
            type(state) is not int or state not in range(6) or not number(progress) or
            # Native 13699633 frames 378-438. While the ability is running
            # the progress bar is replaced by a timer and reports -1.
            not (0<=progress<=100 or (state==ACTIVE and progress==-1))):
        return None
    return dict(name=name,vehicle=vehicle,slot_id=slot['slot_entity_id'],meter_id=slot['state_entity_id'],
                state=state,progress=progress,ready=state==CHARGED and progress==100,
                active=state==ACTIVE)


def secondary_window(world,frame,*,extend):
    """Visible range and mechanical arc only. The planner supplies terrain clearance separately."""
    from .own_weapon_ranges import decode_own_weapon_ranges
    from .secondary_state import decode_secondary_state
    own=next((s for s in world.ships if s.own),None)
    if (not own or not own.alive or not supported_ship(own_id(frame))
            or (extend and not spec(own_id(frame))) or not number(own.heading_degrees) or
            decode_secondary_state(frame).get('enabled') is not True):
        return dict(reason='secondary_not_enabled_or_own_pose_unavailable',contacts=[])
    ranges=decode_own_weapon_ranges(world,frame,world.game_clock+world.age_seconds)
    current=ranges.get('secondary_range_km')
    if not current:
        return dict(reason='secondary_range_not_verified',contacts=[])
    # GSMaxDist is hypothetical *before* activation only. Once ACTIVE the
    # game's measured range already includes the bonus.
    config=spec(own_id(frame))
    factor=config['modifiers'].get('GSMaxDist',1.) if extend and config else 1.
    limit=current*factor
    from .fleet_weapons import secondary_battery
    try:
        mounts=secondary_battery(own_id(frame),frame=frame)['mounts']
    except ValueError:
        return dict(reason='secondary_hull_not_verified',contacts=[])
    seen={s.get('uiId'):s for s in frame.get('visible_ships',[]) if isinstance(s,dict)}
    contacts=[]
    for enemy in world.ships:
        raw=seen.get(enemy.entity_id) or {}
        if (enemy.own or not enemy.alive or enemy.team_id==own.team_id or raw.get('teamId')!=enemy.team_id
                or raw.get('alive') not in (True,1)
                or not number(enemy.distance_km) or not 0<enemy.distance_km<=limit):
            continue
        # The visible-enemy API usually has a marker but no native pose.
        # Never subtract native from map units, and keep each axis scale.
        if own.native_xz and enemy.native_xz:
            east=enemy.native_xz[0]-own.native_xz[0]
            north=enemy.native_xz[1]-own.native_xz[1]
        elif (own.map_xy and enemy.map_xy and number(world.map_width_km) and world.map_width_km>0
              and number(world.map_height_km) and world.map_height_km>0):
            east=(enemy.map_xy[0]-own.map_xy[0])*world.map_width_km
            north=(own.map_xy[1]-enemy.map_xy[1])*world.map_height_km
        else:
            continue
        if not east and not north:
            continue
        bearing=degrees(atan2(east,north))-own.heading_degrees
        share=sum(m['weight'] for m in mounts if available(bearing,
                  dict(horizSector=m['sectorDegrees'],deadZone=m['deadZonesDegrees']),m['baseDegrees']))
        if share>0:
            contacts.append(dict(target_id=enemy.entity_id,range_km=enemy.distance_km,
                                 relative_deg=bearing%360,side_fraction=share))
    contacts.sort(key=lambda t:(-t['side_fraction'],t['range_km']))
    return dict(reason='secondary_opportunity' if contacts else 'no_target_in_secondary_arc_and_range',
                current_km=current,eligible_km=limit,contacts=contacts)


def clear_secondary_target(decision,world,observation):
    """Only release a secondary boost for a contact with a current clear line."""
    proposal=((decision.get('foundation') or {}).get('proposal') or {})
    strategy=proposal.get('strategy') or {}
    clear=strategy.get('secondaryClearIds')
    if (not isinstance(clear,list) or not all(isinstance(v,str) for v in clear) or
            type(proposal.get('sourceSequence')) is not int or
            proposal['sourceSequence']>world.sequence or not number(proposal.get('issuedAt')) or
            not 0<=world.game_clock-proposal['issuedAt']<=1.5):
        return None
    if observation.get('name')==INSTRUCTION and 'secondaryBoostContacts' in strategy:
        opportunities=strategy['secondaryBoostContacts']
        if not isinstance(opportunities,list):
            return None
        clear=set(clear).intersection(r.get('id') for r in opportunities
                                      if isinstance(r,dict) and isinstance(r.get('id'),str) and r.get('useful') is True)
    for contact in observation.get('trigger_evidence',{}).get('contacts',[]):
        if str(contact['target_id']) in clear:
            return contact['target_id']
    return None
