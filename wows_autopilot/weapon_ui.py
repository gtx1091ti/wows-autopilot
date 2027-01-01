"""Decode versioned own-battery UI state; never authorize a shot from it alone."""
from .client_data import profile as client_profile
from .world_state import component_rows, number


def weapon_subject(proposal):
    """Share one gun subject even when a different contact guides the helm.

    In a sector hold the tactical subject remains eligible for a secondary
    priority mark. This helper never grants main-weapon authorization.
    """
    current = (proposal.get('execution') or {}).get('fireTarget')
    if current is not None:
        return current
    return (proposal.get('tactical') or {}).get('target')


def observed_weapon_mode(frame, *, allow_legacy=False):
    """Read the bound own UI controller. Legacy fallback is for archived observations."""
    rows=(frame.get('components',{}).get('global',{}).get('selfVehicle') or [])
    own_id=(frame.get('own_ship') or {}).get('uiId')
    if (type(own_id) is not int or not isinstance(rows,list) or len(rows)!=1
            or not isinstance(rows[0],dict) or rows[0].get('entity_id')!=own_id):
        return None
    data=rows[0].get('data') or {}
    controller=data.get('weapon_controller')
    value=controller.get('selectedWeapon') if isinstance(controller,dict) else None
    if allow_legacy and 'weapon_controller' not in data:
        value=data.get('selectedWeapon')
    return value if type(value) is int else None


def _gun_progress(gun,entity,identity):
    """Read a same-entity progress pair, with no assumption about its unit."""
    raw=gun.get('reload_progress')
    if (not isinstance(raw,dict) or raw.get('state')!='candidate_observation'
            or raw.get('binding')!='same_main_gun_ui_entity'
            or type(raw.get('entity_id')) is not int or raw['entity_id']!=entity
            or type(raw.get('gun_id')) is not int or raw['gun_id']!=identity):
        return None
    data=raw.get('progress')
    if not isinstance(data,dict):return None
    lo,hi,value=(data.get(k) for k in ('min','max','value'))
    if not all(number(v) for v in (lo,hi,value)) or lo!=0 or not 0<=value<=hi or hi<=0:
        return None
    return {'max':hi,'value':value}


def decode_main_ui(frame,schema):
    """Live receipts must belong to the activated client."""
    return _decode(frame,schema,client_profile.calibrated)


def decode_reference_ui(frame,schema):
    """Decode a pinned review against its own historic schema, never the live client."""
    return _decode(frame,schema,lambda observed,reference: observed==reference)


def _decode(frame,schema,version_matches):
    result={'state':'unavailable','guns':[],'missing':[],'weapon_release_authorized':False,
            'firing_solution_valid':None,'main_lock_semantics_live_verified':False}
    build=str(frame.get('game_version','')).split(',')[-1]
    if not version_matches(build,schema['build']):
        result['missing'].append('schema_build_mismatch');return result
    own=frame.get('own_ship') or {};camera=component_rows(frame,'camera')
    self_rows=frame.get('components',{}).get('global',{}).get('selfVehicle',[])
    own_ui=own.get('uiId');own_vehicle=own.get('status',{}).get('vehicle_id')
    alive=lambda value:type(value) in (bool,int) and value==1
    if (type(own_ui) is not int or type(own_vehicle) is not int or not alive(own.get('alive')) or
        len(camera)!=1 or camera[0].get('observing') is not False or camera[0].get('observedShipId')!=own_vehicle or
        not isinstance(self_rows,list) or len(self_rows)!=1 or self_rows[0].get('entity_id')!=own_ui):
        result['missing'].append('own_observed_ship_binding');return result
    global_rows=frame.get('components',{}).get('global',{})
    def index(name):
        rows=global_rows.get(name,[])
        if not isinstance(rows,list):raise ValueError('invalid component collection '+name)
        indexed={}
        for row in rows:
            identity=row.get('entity_id');data=row.get('data')
            if type(identity) is not int or not isinstance(data,dict) or identity in indexed:raise ValueError('ambiguous component identity '+name)
            indexed[identity]=data
        return indexed
    try:gun_rows=index('gun');target_rows=index('gunTarget')
    except ValueError as error:
        result['missing'].append(str(error));return result
    names={value:key for key,value in schema['gun_states'].items()};main_type=schema['weapon_types']['ARTILLERY'];ids=set()
    for entity,gun in gun_rows.items():
        if gun.get('type')!=main_type:continue
        identity=gun.get('id');state=gun.get('state');target=target_rows.get(entity,{})
        if type(identity) is not int or identity<0 or identity&255!=main_type or identity in ids:
            result['missing'].append('ambiguous_main_gun_id');continue
        ids.add(identity);known=type(state) is int and state in names
        ready=state==schema['gun_states']['READY'] if known else None
        aligned=target.get('rotated') if type(target.get('rotated')) is bool else None
        invalid=target.get('invalid') if type(target.get('invalid')) is bool else None
        unreachable=target.get('unreachable') if type(target.get('unreachable')) is bool else None
        valid=aligned and not invalid and not unreachable if all(v is not None for v in (aligned,invalid,unreachable)) else None
        result['guns'].append({'ui_entity_id':entity,'ui_gun_id':identity,'encoded_gun_number':identity>>8,
                               'reported_index':gun.get('index'),'state_code':state,'state_name':names.get(state) if known else None,
                               'reload_ready_from_ui':ready,'aim_ready_from_ui':valid,
                               'rotated':aligned,'invalid':invalid,'unreachable':unreachable,
                               'raw_damage_status':gun.get('status'),
                               'reload_sample':_gun_progress(gun,entity,identity),
                               'ui_fire_conditions_met':ready is True and valid is True,
                               'static_model_mount_binding_verified':False})
    visible=[s for s in frame.get('visible_ships',[]) if alive(s.get('alive')) and s.get('teamId')!=own.get('teamId')]
    candidates=[]
    for ship in visible:
        target=frame.get('components',{}).get('visible_entities',{}).get(str(ship.get('uiId')),{}).get('target',{})
        flags=target.get('flags')
        if type(flags) is int and flags>=0 and flags&schema['main_lock_bit_candidate']:candidates.append(ship['uiId'])
    control=own.get('fire_control') or {}
    selected=control.get('selected_ammo_ids') if isinstance(control,dict) else None
    result.update(state='decoded_ui_observation',weapon_own_id=own_ui,
                  weapon_ammo_id=selected.get('main') if isinstance(selected,dict) else None,
                  own_parameter_id=(own.get('parameter_binding') or {}).get('parameter_id'),context=str(frame.get('session'))+'/'+str(frame.get('battle_serial')),
                  source_frame=frame.get('sequence'),observed_at=frame.get('game_clock'),build=build,
                  own_binding_source='selfVehicle UI entity + camera observedShipId == own status vehicle_id; not observing',
                  main_lock_candidate_ids=candidates,
                  main_lock_candidate_source=schema['main_lock_bit_semantics'],
                  ready_ui_gun_ids=[g['ui_gun_id'] for g in result['guns'] if g['reload_ready_from_ui'] is True],
                  ui_ready_and_aimed_gun_ids=[g['ui_gun_id'] for g in result['guns'] if g['ui_fire_conditions_met']],
                  limitations=['UI state is not a verified impact solution or terrain clearance',
                               'gun IDs are UI identities, not yet joined to model hardpoints',
                               'reload/state transitions and weaponSlot.shotCount alone do not prove a main shot',
                               'main target bit interpretation still needs a controlled live switch check'])
    if schema.get('fixed_trial') is not None:
        from .fixed_training import frame_binding
        bound=frame_binding(schema,frame)
        if bound is None:result['missing'].append('fixed_training_battery_mismatch')
        else:result['fixed_trial_capture']=bound.capture
    if not result['guns']:result['missing'].append('main_guns_not_present')
    return result
