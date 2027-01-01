"""Version-bound own consumable observations, activation reasons and ACKs.

These are the current client UI states: READY0, AT_WORK3, RELOAD4. Older
ModsAPI documentation lists a different enum and must not decode this source.
"""
from .client_data import profile as client_profile
from copy import deepcopy
from functools import lru_cache
import json
from math import hypot
from .ship_identity import (supported_ship, LIMITED_DAMAGE_CONTROL, DUTY_DESTROYERS,
                            GERMAN_LARGE_CRUISERS, LATOUCHE_TREVILLE, KHABAROVSK, GUNBOATS)
from .ship_identity import unlimited_damage_control
from .consumable_keys import observed_control, command_peers, INSTRUCTION_COMMAND
from .combat_instruction import INSTRUCTION, spec, observe_meter, secondary_window

from .world_state import component_rows, number


CONSUMABLE_BINDINGS = {
    'damage_control': {'icon':'PCY009_CrashCrewPremium','id':4284653488,'type':0},
    'repair': {'icon':'PCY010_RegenCrewPremium','id':4283604912,'type':8},
    'hydro': {'icon':'PCY016_SonarSearchPremium','id':4277313456,'type':10},
    INSTRUCTION: {'icon':INSTRUCTION,'command':INSTRUCTION_COMMAND},
    'engine_boost': {'icon':'PCY015_SpeedBoosterPremium','id':4278362032,'type':3},
    'auxiliary_boost': {'icon':'PCY087_AuxiliaryTorpedoArmamentBooster','id':4202864560},
}
VALID_STATE = 'decoded_consumable_observation'
_BATTLE_IDENTITY_FIELDS = ('battleType','battleTypeGameParamsId','mapName','scenario','isReplayPlaying')
CONSUMABLE_TRIGGER_POLICY = {
    'damage_control': 'immediate_on_fire_flood_jammed_controls_or_repairable_main_on_unlimited_ship',
    'repair_pool_fraction': .14, 'repair_emergency_health_fraction': .3,
    'hydro_observed_torpedo_alert_km': 8., 'hydro_capable_ship_km': 8.,
    'thresholds_are_engineering_policy_not_detection_ranges': True,
}


@lru_cache(maxsize=1)
def _tactical_catalog():
    # Reuse extracted public ship facts. No client or network reads; the first
    # proposal warms the cache before any immediate pre-keydown revalidation.
    from .tactics import TacticalEvaluator
    return TacticalEvaluator(client_profile.index_path().parent)


@lru_cache(maxsize=256)
def _torpedo_capable(parameter_id):
    if type(parameter_id) is not int or parameter_id <= 0:
        return None
    try:
        profile = _tactical_catalog().profile(parameter_id)
        return profile.get('has_torpedoes') if profile else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def repairable_main_guns(frame):
    """Build 13699633 Weapons.GUN_STATE.REPAIRABLE is [CRITICAL, BROKEN].

    A destroyed gun (8), reloading gun (3) or damaged but operating gun
    does not warrant a press. The module wrapper can omit critTimer.
    """
    result=set()
    states={}
    for row in component_rows(frame,'gun'):
        index,state=row.get('index'),row.get('state')
        if (type(row.get('type')) is not int or row['type']!=0 or type(index) is not int
                or index<0 or type(state) is not int):
            continue
        states.setdefault(index,set()).add(state)
    for index,values in states.items():
        if len(values)==1 and values.issubset({7,11}):
            result.add(index)
    # Same-order main artillery modules were observed with state 2 and
    # positive HP during incapacitation. Only fill an absent HUD slot.
    modules=(frame.get('own_ship') or {}).get('artillery_modules')
    for index,m in enumerate(modules if isinstance(modules,list) else ()):
        if not isinstance(m,dict) or type(m.get('type')) is not int or m['type']!=1:
            continue
        hp=m.get('currentHP')
        if number(hp) and hp<=0:
            result.discard(index)
        elif index not in states and m.get('state')==2 and number(hp) and hp>0:
            result.add(index)
    return sorted(result)


def consumable_trigger(world, frame, name):
    """One trigger policy shared by proposal and actual pre-keydown checks.

    Hydro is a precaution, not an evasive steering order or proof that a nearby
    ship makes the joint engagement relation unfavorable. Unknown torpedo
    capability does not create a ship-based trigger. Actual observed enemy torpedoes
    are a separate sufficient trigger inside the declared alert envelope.
    """
    own = next((s for s in world.ships if s.own), None)
    result = {'triggered': False, 'reason': 'no_current_trigger', 'evidence': {},
              'policy': deepcopy(CONSUMABLE_TRIGGER_POLICY)}
    if own is None or not own.alive or not number(own.hp) or not number(own.max_hp) or not 0 < own.hp <= own.max_hp:
        return dict(result, reason='living_own_health_unavailable')
    health = (frame.get('own_ship') or {}).get('health') or {}
    status = (frame.get('own_ship') or {}).get('status') or {}
    # The documented predicate returns a Boolean, but build13699633's live
    # wrapper also returned integer2 while burning (181448 full journal).
    # Treat positive integer status as active; do not infer a fire/flood count.
    active = lambda value: value is True or type(value) is int and value > 0
    if name == 'damage_control':
        fire, flood = active(status.get('burning')), active(status.get('flooding'))
        jammed=sorted((set(getattr(world,'jammed_axes',()))|set(getattr(world,'damaged_axes',())))
                      & {'telegraph','rudder'})
        parameter=((frame.get('own_ship') or {}).get('parameter_binding') or {}).get('parameter_id')
        supplies=[c.get('num') for c in (frame.get('own_ship') or {}).get('consumables',())
                  if isinstance(c,dict) and c.get('icon')==CONSUMABLE_BINDINGS['damage_control']['icon']]
        unlimited=unlimited_damage_control(parameter) and supplies in ([-1],[float('inf')])
        turrets=repairable_main_guns(frame) if unlimited else []
        return dict(result, triggered=fire or flood or bool(jammed or turrets),
            reason='observed fire or flooding; immediate damage-control policy' if fire or flood else
                   'observed jammed ship controls' if jammed else
                   'repairable main battery incapacitation' if turrets else 'no_observed_fire_or_flooding',
            evidence={'burning': status.get('burning'), 'flooding': status.get('flooding'),
                'burning_active':fire,'flooding_active':flood,'jammed_axes':jammed,
                'repairable_main_guns':turrets,
                'status_semantics':'Boolean or positive integer means active; exact count not inferred'})
    if name == 'repair':
        pool, per_use = health.get('regenerationHealth'), health.get('regenPerUsage')
        if not number(pool) or pool < 0 or not number(per_use) or per_use <= 0:
            return dict(result, reason='repair_pool_or_per_use_amount_unavailable')
        threshold = min(per_use, CONSUMABLE_TRIGGER_POLICY['repair_pool_fraction']*own.max_hp)
        # A gunboat with spare charges can use half a heal while kiting
        # and start the cooldown early. Preserve the last charge policy.
        if getattr(own,'parameter_id',None) in GUNBOATS:
            uses=[c.get('num') for c in (frame.get('own_ship') or {}).get('consumables') or ()
                  if isinstance(c,dict) and c.get('icon')==CONSUMABLE_BINDINGS['repair']['icon']]
            if len(uses)==1 and type(uses[0]) is int and uses[0]>1:
                threshold=min(threshold,per_use*.5)
        emergency = own.hp/own.max_hp < CONSUMABLE_TRIGGER_POLICY['repair_emergency_health_fraction']
        triggered = pool > 0 and (pool >= threshold or emergency)
        return dict(result, triggered=triggered,
            reason='recoverable pool sufficient or low-health emergency' if triggered else 'recoverable_pool_below_policy_threshold',
            evidence={'recoverable_health': pool, 'threshold': threshold, 'per_usage': per_use,
                      'low_health_emergency': emergency})
    if name in (INSTRUCTION,'auxiliary_boost'):
        meter=observe_meter(frame) if name==INSTRUCTION else None
        if name==INSTRUCTION and (not meter or not meter['ready']):
            return dict(result,reason='instruction_not_charged')
        window=secondary_window(world,frame,extend=name==INSTRUCTION)
        return dict(result,triggered=bool(window['contacts']),reason=window['reason'],
                    evidence=window,policy='secondary_arc_range_and_terrain')
    if name=='engine_boost':
        # Acceleration and reversing benefit too. Availability, ownership,
        # cooldown and remaining charges are verified by the slot decoder.
        return dict(result,triggered=True,reason='engine_boost_ready',
                    evidence=dict(telegraph=getattr(world,'telegraph',None),speed=world.speed_knots),
                    policy='use_when_ready')
    if name != 'hydro':
        raise ValueError('known consumable trigger required')
    own_native = getattr(own, 'native_xz', None)
    unit = getattr(world, 'native_unit_km', None)
    if own_native and all(number(v) for v in own_native) and number(unit) and unit > 0:
        for torpedo in (frame.get('visible_torpedoes') or [])[:128]:
            position, team = torpedo.get('position') or {}, torpedo.get('ownerTeamId')
            if type(team) is not int or team < 0 or team == own.team_id or not all(number(position.get(k)) for k in ('x', 'z')):
                continue
            distance = hypot(position['x']-own_native[0], position['z']-own_native[1])*unit
            if distance <= CONSUMABLE_TRIGGER_POLICY['hydro_observed_torpedo_alert_km']:
                return dict(result, triggered=True, reason='observed hostile torpedo inside hydro alert envelope',
                    evidence={'torpedo_id': torpedo.get('uiId'), 'distance_km': distance,
                              'trajectory_or_arrival_time_verified': False})
    raw_visible = {s.get('uiId'): s for s in frame.get('visible_ships', []) if isinstance(s, dict)}
    for enemy in world.ships:
        raw = raw_visible.get(enemy.entity_id)
        if (enemy.own or not enemy.alive or enemy.team_id == own.team_id or raw is None or
                raw.get('teamId') != enemy.team_id or raw.get('alive') not in (True, 1) or
                not number(enemy.distance_km) or not 0 < enemy.distance_km <= CONSUMABLE_TRIGGER_POLICY['hydro_capable_ship_km']):
            continue
        parameter = getattr(enemy, 'parameter_id', None)
        if (raw.get('parameter_binding') or {}).get('parameter_id') != parameter or _torpedo_capable(parameter) is not True:
            continue
        return dict(result, triggered=True, reason='visible torpedo-capable enemy within hydro alert range',
            evidence={'target_id': enemy.entity_id, 'parameter_id': parameter, 'distance_km': enemy.distance_km,
                'torpedo_capability_source': 'versioned extracted ship configuration',
                'position_basis': 'observed_ship_distance', 'strategic_evasion_required': False})
    return result


@lru_cache(maxsize=8)
def _normalized_asymmetric_binding(serialized):
    # Scope already validated this small static object. Verify its provenance
    # once here as well, rather than reading files in every pre-keydown callback.
    from .training_scope import validate_asymmetric_battle_binding
    supplied=json.loads(serialized)
    expected=validate_asymmetric_battle_binding(supplied,build=supplied.get('build'),map_name=supplied.get('mapName'))
    if supplied!=expected:
        raise ValueError('normalized asymmetric scope binding required')
    return expected


def consumable_identity(name, parameter_id):
    expected=CONSUMABLE_BINDINGS[name]
    if name==INSTRUCTION:
        config=spec(parameter_id)
        return dict(expected,ident=config['rageModeName'] if config else None,unlimited=True)
    if name=='repair' and parameter_id==KHABAROVSK:
        # The enhanced heal shares the API icon and type. Only its HUD
        # identifier changes. The slot and command still come from the ship.
        return dict(expected,ident='consumable_PCY010_RegenCrew_Eheal_Premium',unlimited=False)
    limited=name=='damage_control' and parameter_id in LIMITED_DAMAGE_CONTROL
    return dict(expected, ident='consumable_PCY009_CrashCrew_Limited_Premium' if limited
                else 'consumable_'+expected['icon'], unlimited=name=='damage_control' and unlimited_damage_control(parameter_id))


def bounded_charges(cap, binding):
    if binding.get('unlimited') is True and binding.get('charges')==-1:
        return cap
    return min(cap,binding['charges'])


def decode_consumable_observation(world, frame, now_game, name, *, battle_binding=None):
    if name not in CONSUMABLE_BINDINGS:
        raise ValueError('known consumable name required')
    def unavailable(reason):
        return {'state':'consumable_observation_unavailable','name':name,'reason':reason,
                'ready':False,'triggered':False,'eligible':False,'effect_verified':False}
    own=frame.get('own_ship') or {}
    if ((frame.get('session'),frame.get('battle_serial'),frame.get('sequence'),frame.get('game_clock')) !=
            (world.source_session,world.battle_serial,world.sequence,world.game_clock) or
            str(frame.get('game_version','')).split(',')[-1]!=client_profile.build() or
            not supported_ship((own.get('parameter_binding') or {}).get('parameter_id')) or own.get('uiId')!=world.own_id):
        return unavailable('own_consumable_context_or_build_mismatch')
    if (not number(now_game) or not 0<=now_game-world.game_clock<=.75 or
            not number(world.age_seconds) or not 0<=world.age_seconds<=.75):
        return unavailable('own_consumable_observation_expired')
    typed=[s for s in world.ships if s.own]
    camera=component_rows(frame,'camera')
    self_rows=frame.get('components',{}).get('global',{}).get('selfVehicle',[])
    info=component_rows(frame,'battleInfo')
    formal=None
    if battle_binding is not None:
        try:
            formal=_normalized_asymmetric_binding(json.dumps(battle_binding,sort_keys=True,allow_nan=False))
        except (ValueError,TypeError,KeyError,OSError):
            return unavailable('normalized_asymmetric_consumable_scope_required')
        if (len(info)!=1 or any(info[0].get(k)!=formal[k] for k in _BATTLE_IDENTITY_FIELDS) or
                type(info[0].get('battleTypeGameParamsId')) is not int or info[0].get('isReplayPlaying') is not False or
                world.map_name!=formal['mapName']):
            return unavailable('asymmetric_consumable_battle_binding_mismatch')
    elif len(info)!=1 or info[0].get('battleType')!='TrainingBattle':
        return unavailable('training_consumable_scope_required')
    if (len(typed)!=1 or typed[0].entity_id!=world.own_id or not typed[0].alive or
            not number(typed[0].hp) or not number(typed[0].max_hp) or not 0<typed[0].hp<=typed[0].max_hp or
            own.get('alive') not in (True,1) or len(info)!=1 or
            frame.get('battle_started') is not True or len(camera)!=1 or camera[0].get('observing') is not False or
            type(camera[0].get('observedShipId')) is not int or
            camera[0]['observedShipId']!=(own.get('status') or {}).get('vehicle_id') or
            not isinstance(self_rows,list) or len(self_rows)!=1 or self_rows[0].get('entity_id')!=world.own_id):
        return unavailable('living_own_surface_consumable_owner_unavailable')
    raw_rows=own.get('consumables')
    ui_rows=frame.get('components',{}).get('global',{}).get('battleConsumable')
    if not isinstance(raw_rows,list) or not isinstance(ui_rows,list):
        return unavailable('consumable_sources_missing')
    expected=consumable_identity(name,own['parameter_binding']['parameter_id'])
    parameter=own['parameter_binding']['parameter_id']
    peers=command_peers(frame)
    if name==INSTRUCTION:
        if not spec(parameter) or not own.get(INSTRUCTION):
            return unavailable('consumable_not_equipped')
        meter=observe_meter(frame)
        if (meter is None or info[0].get('isReplayPlaying') is not False or
                getattr(typed[0],'parameter_id',None)!=parameter or not raw_rows or not ui_rows):
            return unavailable('own_instruction_slot_or_meter_mismatch')
        control,reason=observed_control(own[INSTRUCTION],peers,instruction=True,frame=frame)
        key=control['key'] if control else None
        trigger=consumable_trigger(world,frame,name)
        # -1 means repeatable. A new activation requires a fresh, fully
        # charged meter after the previous ACTIVE edge. It is not a slot count.
        binding=dict(schema=2,index=None,key=key,control=control,build=client_profile.build(),ship_parameter_id=parameter,
            capture_id=(frame.get('probe_sampling',{}).get('capture_limits') or {}).get('id'),
            context=[world.source_session,world.battle_serial],own_id=world.own_id,
            battle_identity={k:info[0].get(k) for k in _BATTLE_IDENTITY_FIELDS},battle_binding=deepcopy(formal),
            source_frame=world.sequence,observed_at=world.game_clock,name=name,ui_entity_id=meter['slot_id'],
            meter_id=meter['meter_id'],vehicle=meter['vehicle'],progress=meter['progress'],
            charges=-1,state=meter['state'],**expected)
        return dict(state=VALID_STATE,name=name,key=key,binding=binding,key_unavailable_reason=reason,
            ready=meter['ready'],triggered=trigger['triggered'],eligible=meter['ready'] and trigger['triggered'],
            trigger_reason=trigger['reason'],trigger_evidence=trigger['evidence'],trigger_policy=trigger['policy'],
            current_state=meter['state'],charges=-1,is_locked=not meter['ready'],work_time_left=None,
            effect_verified=False,input_sent=False)
    if name in ('engine_boost','auxiliary_boost'):
        if (parameter!=LATOUCHE_TREVILLE
                and not (name=='engine_boost' and parameter in DUTY_DESTROYERS)
                and not (name=='auxiliary_boost' and parameter in GERMAN_LARGE_CRUISERS)):
            return unavailable('consumable_not_equipped')
        if info[0].get('isReplayPlaying') is not False or getattr(typed[0],'parameter_id',None)!=parameter:
            return unavailable('live_booster_owner_unavailable')
    api=[c for c in raw_rows if isinstance(c,dict) and c.get('icon')==expected['icon']]
    matches=[r for r in ui_rows if isinstance(r,dict) and isinstance(r.get('data'),dict) and
             (r['data'].get('ident')==expected['ident'] or r['data'].get('id')==expected['id'])]
    if not api and not matches and raw_rows and ui_rows:
        return unavailable('consumable_not_equipped')
    if len(api)!=1 or len(matches)!=1:
        return unavailable('consumable_icon_or_slot_ambiguous')
    api=api[0];row=matches[0];ui=row['data']
    index=ui.get('index')
    if name=='auxiliary_boost':
        # The optional alternative to sonar. Require the exact build ID, icon,
        # ident and a single stable native enum. Never infer this from a slot.
        if (type(ui.get('type')) is not int or not 0<ui['type']<256 or
                any(p.get('type')==ui['type'] and p is not ui for p in peers) or
                any(isinstance(c,dict) and c.get('icon')==CONSUMABLE_BINDINGS['hydro']['icon'] for c in raw_rows)):
            return unavailable('auxiliary_booster_slot_mismatch')
        expected=dict(expected,type=ui['type'])
    if (type(row.get('entity_id')) is not int or type(index) is not int or index not in range(6) or
            sum(p.get('index')==index and p.get('ownerSquadronId')==-1 for p in peers)!=1 or
            any(type(ui.get(k)) is not type(expected[k]) or ui[k]!=expected[k] for k in ('ident','id','type')) or
            ui.get('ownerSquadronId')!=-1 or ui.get('selectedActivationMode')!=1 or
            type(ui.get('isLocked')) is not bool):
        return unavailable('consumable_ui_binding_or_manual_mode_mismatch')
    state,charges=api.get('currentState'),api.get('num')
    if type(charges) is float and charges==float('inf') and expected['unlimited']:
        charges=-1  # archived frames captured before finite JSON normalization
    if (type(state) is not int or state not in range(8) or type(charges) is not int or
            (charges<0 and not (charges==-1 and expected['unlimited'])) or
            type(ui.get('state')) is not int or ui['state']!=state or
            type(ui.get('currentCharge')) is not int or ui['currentCharge']!=charges):
        return unavailable('consumable_api_ui_state_or_charge_disagreement')
    health=own.get('health') or {};status=own.get('status') or {}
    if health.get('health')!=typed[0].hp or health.get('maxHealth')!=typed[0].max_hp:
        return unavailable('consumable_own_health_binding_mismatch')
    if name=='repair':
        recoverable,per_use=health.get('regenerationHealth'),health.get('regenPerUsage')
        if not number(recoverable) or recoverable<0 or not number(per_use) or per_use<=0:
            return unavailable('repair_pool_or_per_use_amount_unavailable')
    trigger=consumable_trigger(world,frame,name)
    control,reason=observed_control(ui,peers,frame=frame)
    key=control['key'] if control else None
    ready=state==0 and (charges>0 or charges==-1) and ui['isLocked'] is False
    binding={'schema':2,'index':index,'key':key,'control':control,'build':client_profile.build(),'ship_parameter_id':own['parameter_binding']['parameter_id'],
        'capture_id':(frame.get('probe_sampling',{}).get('capture_limits') or {}).get('id'),
        'context':[world.source_session,world.battle_serial],'own_id':world.own_id,
        'battle_identity':{key:info[0].get(key) for key in _BATTLE_IDENTITY_FIELDS},
        'battle_binding':deepcopy(formal),
        'source_frame':world.sequence,'observed_at':world.game_clock,'name':name,
        **expected,'ui_entity_id':row['entity_id'],'charges':charges,'state':state}
    return {'state':VALID_STATE,'name':name,'key':key,'binding':binding,'key_unavailable_reason':reason,
        'ready':ready,'triggered':trigger['triggered'],'eligible':ready and trigger['triggered'],
        'trigger_reason':trigger['reason'],'trigger_evidence':trigger['evidence'],'trigger_policy':trigger['policy'],
        'current_state':state,'charges':charges,'is_locked':ui['isLocked'],
        'work_time_left':health.get('regenWorkTimeLeft') if name=='repair' else None,
        'effect_verified':False,'input_sent':False}


def acknowledge_consumable(binding, world, frame, now_game, *, battle_binding=None):
    """A newer bound API/UI edge, never a claim from key insertion or a timer."""
    result={'confirmed':False,'effect_verified':False,'name':binding.get('name')}
    after=decode_consumable_observation(world,frame,now_game,binding.get('name'),battle_binding=battle_binding)
    if after['state']!=VALID_STATE:
        return dict(result,reason=after['reason'])
    current=after['binding']
    stable=('schema','build','ship_parameter_id','capture_id','context','own_id','name','key','icon','ident','id','index','type','ui_entity_id',
            'battle_identity','battle_binding','control','unlimited','meter_id','vehicle','command')
    if any(current.get(k)!=binding.get(k) for k in stable):
        return dict(result,reason='consumable_ack_binding_changed')
    inserted=binding.get('input_game_clock')
    if (not number(inserted) or world.sequence<=binding['source_frame'] or
            world.game_clock<=inserted or current['charges']>binding['charges']):
        return dict(result,reason='consumable_ack_not_new_post_input_observation')
    changed=(current['state']==3 or current['charges']<binding['charges'])
    if binding['name']==INSTRUCTION:
        changed=(binding.get('state')==2 and binding.get('progress')==100 and current['state']==3)
    return dict(result,confirmed=changed,reason='new_active_or_charge_edge' if changed else 'awaiting_state_edge',
                source_frame=world.sequence,observed_at=world.game_clock,state_after=current['state'],
                charges_before=binding['charges'],charges_after=current['charges'],
                work_time_left=after['work_time_left'],binding=deepcopy(current))
