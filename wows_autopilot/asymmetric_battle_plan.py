"""One-shot formal battle plan binding. No client deployment or input calls."""
from .client_data import profile as client_profile
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from math import isfinite

from .training_profile import ASYMMETRIC, training_profile_limits, consumable_profile_limits, validate_profile_capture
from .training_scope import validate_asymmetric_battle_binding
from .world_state import component_rows
from .consumable_observation import bounded_charges, VALID_STATE, consumable_identity
from .director_training_bridge import checked_public_map
from .secondary_state import decode_secondary_state
from .ship_identity import SCHLIEFFEN, supported_ship, KNIFE_SHIPS, DUTY_DESTROYERS, GUNBOATS
from .ship_roles import combat_profile, validate_combat_profile
from .duty_plan import expected_mode, validate_requested_identity
from .own_weapon_ranges import decode_own_weapon_ranges
from .consumable_budget import observed_consumable_budget
from .fleet_motion import bind_motion_profile, FleetModels
from .fleet_weapons import initial_ammo, gun_count, shell_type

EXPERIMENT = 'director_asymmetric_battle'
OWN_PARAMETER = SCHLIEFFEN
BUILD = client_profile.build()
BATTLE_FIELDS = ('battleType','battleTypeGameParamsId','mapName','scenario','isReplayPlaying')


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def capture_identity(limits):
    result=deepcopy(limits)
    if result.get('start_when')=='battle_active':result.pop('start_when')
    return result


def observed_battle_binding(frame,plan=None):
    info=component_rows(frame,'battleInfo')
    if len(info)!=1:raise ValueError('unique fresh battle information required')
    return validate_asymmetric_battle_binding({k:info[0].get(k) for k in BATTLE_FIELDS},
        build=BUILD,map_name=info[0].get('mapName'),duty_mode=expected_mode(plan or {}))


def bound_own_ship_destroyed(frame,plan):
    own=frame.get('own_ship') or {}
    uid=(plan.get('battle_identity') or {}).get('own_entity_id')
    health=((frame.get('components') or {}).get('visible_entities') or {}).get(str(uid),{}).get('health') or {}
    return (uid is not None and own.get('uiId')==uid and own.get('alive')==0
            and health.get('isAlive') is False and type(health.get('value')) in (int,float)
            and health['value']==0 and type(health.get('max')) in (int,float) and health['max']>0)


def validate_asymmetric_frame(frame,plan,context=None,*,now_utc=None):
    if (not isinstance(plan,dict) or plan.get('experiment')!=EXPERIMENT or plan.get('training_profile')!=ASYMMETRIC):
        raise ValueError('dedicated asymmetric plan required')
    validate_profile_capture(ASYMMETRIC,plan.get('capture_limits') or {})
    if not isinstance(frame,dict) or frame.get('schema')!=2 or frame.get('battle_started') is not True:
        raise ValueError('active formal battle frame required')
    binding=observed_battle_binding(frame,plan)
    if binding!=plan.get('battle_binding'):raise ValueError('formal battle map/scenario binding changed')
    original=plan.get('battle_identity') or {}; own=frame.get('own_ship') or {}
    validate_requested_identity(plan,original.get('own_parameter_id'),binding)
    identity=(frame.get('session'),frame.get('battle_serial'))
    if (not isinstance(identity[0],str) or not identity[0] or type(identity[1]) is not int or identity[1]<1 or
        identity!=(original.get('session'),original.get('battle_serial')) or context is not None and identity!=tuple(context) or
        str(frame.get('game_version','')).split(',')[-1].strip()!=BUILD or own.get('uiId')!=original.get('own_entity_id') or
        not supported_ship(original.get('own_parameter_id')) or
        not supported_ship((own.get('parameter_binding') or {}).get('parameter_id')) or
        (own.get('parameter_binding') or {}).get('parameter_id')!=original['own_parameter_id']):
        raise ValueError('formal capture/session/own binding changed')
    limits=(frame.get('probe_sampling') or {}).get('capture_limits') or {}
    if capture_identity(limits)!=capture_identity(plan['capture_limits']):
        raise ValueError('formal capture purpose or original quota changed')
    if (type(frame.get('sequence')) is not int or frame['sequence']<original.get('source_sequence',-1) or
        type(frame.get('game_clock')) not in (int,float) or not isfinite(frame['game_clock']) or
        frame['game_clock']<original.get('source_game_clock',float('inf'))):
        raise ValueError('formal source frame regressed')
    at=datetime.fromisoformat(frame['utc'].replace('Z','+00:00'))
    if at.tzinfo is None:at=at.replace(tzinfo=timezone.utc)
    age=((now_utc or datetime.now(timezone.utc))-at).total_seconds()
    if not 0<=age<=.75:raise ValueError('formal capture frame stale or future')
    return identity


class BoundAsymmetricWeaponUI:
    """Apply same-build UI decoding only to the original formal battle capture."""
    def __init__(self, plan):
        if plan.get('stage')!='battle_bound' or plan.get('director_asymmetric_authorized') is not True:
            raise ValueError('bound asymmetric execution plan required for weapon UI')
        self.parameter_id=plan['battle_identity']['own_parameter_id']
        self.ammo_id=plan.get('initial_main_ammo_id')
        self.armament=deepcopy((plan.get('motion_loadout') or {}).get('armament'))
        if self.armament is not None and self.armament.get('ship')!=self.parameter_id:
            raise ValueError('fitted battery and formal UI ship differ')
        self.plan=deepcopy({k:plan[k] for k in ('experiment','training_profile','battle_binding',
                                                'battle_identity','capture_limits')})
        # The formal UI performs the same mode and ship check as the host.
        # A legacy plan has no schedule; an explicit Co-op card must survive.
        if 'duty_step' in plan:
            self.plan['duty_step']=deepcopy(plan['duty_step'])

    def matches(self, frame):
        try:
            validate_asymmetric_frame(frame,self.plan)
        except (ValueError,KeyError,TypeError,AttributeError):
            return False
        return True


def initial_consumable_budget(world,frame,battle_binding,*,enabled):
    return observed_consumable_budget(world,frame,ASYMMETRIC,enabled=enabled,battle_binding=battle_binding)


def observed_battle_identity(frame,window):
    own=frame.get('own_ship') or {}
    return {'session':frame.get('session'),'battle_serial':frame.get('battle_serial'),
        'own_entity_id':own.get('uiId'),'own_parameter_id':(own.get('parameter_binding') or {}).get('parameter_id'),
        'source_sequence':frame.get('sequence'),'source_game_clock':frame.get('game_clock'),'source_utc':frame.get('utc'),
        'hwnd':window.get('hwnd'),'pid':window.get('pid'),'executable':window.get('executable')}


def bind_staged_plan(staged,frame,world,hud,window,map_envelope,*,authorize_execution=False,now_utc=None):
    """Bind only an already deployed, explicit stage to one current HUD battle."""
    if (staged.get('experiment')!=EXPERIMENT or staged.get('stage')!='capture_staged' or
        staged.get('training_profile')!=ASYMMETRIC or staged.get('deployed') is not True):
        raise ValueError('explicit deployed asymmetric capture stage required')
    validate_profile_capture(ASYMMETRIC,staged.get('capture_limits') or {})
    capture=staged.get('capture_id');binding=observed_battle_binding(frame,staged)
    identity=observed_battle_identity(frame,window);own=frame.get('own_ship') or {}
    validate_requested_identity(staged,identity['own_parameter_id'],binding)
    if (not isinstance(hud,dict) or hud.get('observed_hud') is not True or hud.get('capture_id')!=capture or
        hud.get('own_parameter_id',identity['own_parameter_id'])!=identity['own_parameter_id'] or
        hud.get('session')!=identity['session'] or hud.get('battle_serial')!=identity['battle_serial'] or
        hud.get('hwnd')!=window.get('hwnd') or type(window.get('hwnd')) is not int or window['hwnd']<=0 or
        type(window.get('pid')) is not int or window['pid']<=0):
        raise ValueError('independently observed matching formal HUD/window required')
    if ((world.source_session,world.battle_serial,world.sequence,world.game_clock,world.own_id)!=
        (identity['session'],identity['battle_serial'],identity['source_sequence'],identity['source_game_clock'],identity['own_entity_id'])):
        raise ValueError('formal world/frame binding mismatch')
    living=[s for s in world.ships if s.own and s.alive]
    if (len(living)!=1 or living[0].entity_id!=identity['own_entity_id'] or own.get('alive') not in (True,1)
            or living[0].parameter_id!=identity['own_parameter_id']):
        raise ValueError('living bound own ship required')
    destroyer=identity['own_parameter_id'] in DUTY_DESTROYERS
    if destroyer and not hud.get('secondary_not_applicable'):
        raise ValueError('missing destroyer readiness proof')
    secondary=not destroyer and staged.get('secondary_lock_authorized') is True
    pending=secondary and hud.get('secondary_restore_pending') is True
    expected=secondary and not pending
    if not destroyer and hud.get('secondary_on_observed' if expected else 'secondary_off_observed') is not True:
        raise ValueError('observed initial formal secondary state required')
    state={} if destroyer else decode_secondary_state(frame)
    if not destroyer and (state.get('state')!='decoded_secondary_state' or state.get('enabled') is not expected):
        raise ValueError('structured initial formal secondary state differs')
    if not isinstance(map_envelope,dict) or map_envelope.get('usable_for_local_navigation') is not True:
        raise ValueError('source-bound public navigation map unavailable')
    public=checked_public_map(map_envelope.get('public_map'))
    report=map_envelope.get('report') or {}
    if (public['mapName']!=binding['mapName'] or public['widthKm']!=world.map_width_km or public['heightKm']!=world.map_height_km or
        (report.get('source_session'),report.get('battle_serial'),report.get('source_frame'))!=
        (world.source_session,world.battle_serial,world.sequence)):
        raise ValueError('public map proof does not belong to binding frame')
    result=deepcopy(staged)
    if destroyer:
        # Neither destroyer role has a secondary battery. Each director
        # retains its own navigation and weapon capabilities.
        result.update(secondary_lock_authorized=False,max_secondary_locks=0,
                      secondary_disabled_confirmed=False,secondary_not_applicable=True)
    result.update(stage='battle_bound',battle_binding=binding,battle_identity=identity,
        public_map=public,public_map_report=deepcopy(report),public_map_sha256=digest(public),
        initial_hud=deepcopy(hud),director_asymmetric_authorized=authorize_execution is True,
        bound_utc=(now_utc or datetime.now(timezone.utc)).isoformat(),
        execution_scope='one original capture, one bound battle, no queue or budget renewal')
    validate_asymmetric_frame(frame,result,now_utc=now_utc)
    ranges=decode_own_weapon_ranges(world,frame,world.game_clock+world.age_seconds)
    if ranges.get('main_range_km') is None:
        raise ValueError('initial fresh own main weapon range proof required')
    result.update(initial_weapon_range_observation=ranges,initial_weapon_range_sha256=digest(ranges))
    motion=bind_motion_profile(frame)
    profile=combat_profile(identity['own_parameter_id'])
    if own.get('subtype') and own['subtype']!=profile['ship_class']:
        raise ValueError('observed ship class differs from combat role')
    result['combat_profile']=profile
    if 'control_preflight' in staged:
        from .battle_keys import BattleKeys
        controls=BattleKeys(staged['control_preflight'],identity['own_parameter_id'])
        frame=controls.control_view(frame)
        controls.observe(frame)
    if profile['solver']=='open_water_gunnery':
        from .training_profile import gunboat_budget
        maximum=staged.get('open_water_default_events',0)
        if maximum:
            if (maximum!=gunboat_budget(staged['training_seconds']) or
                    staged.get('authorized_fire_modes')!=['salvo'] or
                    staged.get('firing_allowed') is not True or
                    (staged['max_main_fire_events'],staged['max_main_fire_clicks'])!=(200,400)):
                raise ValueError('gunboat default differs from original staged grant')
            result.update(max_main_fire_events=maximum,max_main_fire_clicks=2*maximum)
        if (profile['main_ammunition']=='CS' and staged.get('allow_sap_mode') is True
                and staged.get('firing_allowed') is True and authorize_execution is True):
            result['max_main_mode_keys']=min(result['max_main_fire_events'],staged['training_seconds'])
    if profile['solver']=='knife_destroyer' and result.get('consumables_authorized') is True:
        from .knife_depth import equipped_for_coop
        depth=equipped_for_coop(identity['own_parameter_id'],binding)
        if depth and authorize_execution is True:
            result['ship_depth_charge_ammo']=depth.ammo
    result['initial_main_ammo_id']=initial_ammo(frame)
    if result.get('minimum_ready_guns')==4:
        result['minimum_ready_guns']=gun_count(identity['own_parameter_id'])
    result.update(motion_loadout=motion,motion_loadout_sha256=digest(motion))
    limits,proof=initial_consumable_budget(world,frame,binding,enabled=result.get('consumables_authorized') is True)
    result.update(consumable_limits=limits,initial_consumable_observations=proof)
    return result


def validate_bound_plan(plan,args):
    if 'forcedTrainingRoute' in plan:
        raise ValueError('forced route is reserved for the island training host')
    """Structural authority checks. Host additionally verifies installed hashes."""
    caps=training_profile_limits(ASYMMETRIC,parameter_id=(plan.get('battle_identity') or {}).get('own_parameter_id') if isinstance(plan,dict) else None)
    if (not isinstance(plan,dict) or plan.get('experiment')!=EXPERIMENT or plan.get('stage')!='battle_bound' or
        plan.get('training_profile')!=ASYMMETRIC or plan.get('full_battle_training_authorized') is not False):
        raise ValueError('dedicated bound asymmetric single-battle plan required')
    for key in ('director_asymmetric_authorized','camera_inputs_authorized','deployed','fast_projection_enabled',
                'projection_camera_validation_authorized','auto_pause_implemented','navigation_allowed',
                'record_battle_journal','projection_map_calibration_enabled'):
        if plan.get(key) is not True:raise ValueError('explicit formal plan flag required: '+key)
    for key in ('live_tests_paused_by_user','manual_restart_pending','auxiliary_inputs_authorized',
                'stop_recovery_authorized','secondary_shutdown_authorized'):
        if plan.get(key) is not False:raise ValueError('formal plan must disable flag: '+key)
    if not getattr(args,'navigation',False):raise ValueError('formal single-battle navigation required')
    for field in ('recovery_seconds','max_recovery_inputs','secondary_shutdown_seconds'):
        if type(plan.get(field)) is not int or plan[field]!=0:raise ValueError('no gameplay cleanup allowance in formal battle')
    if (type(args.seconds) is not int or not 20<=args.seconds<=caps['max_duration_seconds'] or
        type(plan.get('training_seconds')) is not int or not args.seconds<=plan['training_seconds']<=caps['max_duration_seconds'] or
        type(plan.get('max_navigation_inputs')) is not int or not 1<=plan['max_navigation_inputs']<=caps['max_navigation_inputs'] or
        plan.get('build')!=BUILD):raise ValueError('bounded formal duration/navigation/build required')
    validate_profile_capture(ASYMMETRIC,plan.get('capture_limits') or {})
    capture=plan.get('capture_id')
    if (not isinstance(capture,str) or not capture or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in capture) or
        plan['capture_limits']['id']!=capture or plan['capture_limits']['wall_seconds']<args.seconds+5):
        raise ValueError('safe original formal capture identity and sufficient wall budget required')
    secondary=bool(args.secondary);consumables=bool(args.consumables)
    parameter=(plan.get('battle_identity') or {}).get('own_parameter_id')
    knife=parameter in KNIFE_SHIPS
    if parameter in DUTY_DESTROYERS:
        if secondary or not plan.get('combat_profile') or plan.get('secondary_not_applicable') is not True:
            raise ValueError('destroyer duty requires a bound hull without secondary control')
        from .fire_budget import validate_trial_fire_scope
        validate_trial_fire_scope(plan,args.shots,args.fire_mode,caps['max_fire_events'],profile=ASYMMETRIC)
        if args.shots and (plan.get('firing_allowed') is not True or
                           plan.get('structured_fire_validation_authorized') is not True):
            raise ValueError('destroyer guns require explicit structured gun permission')
    if (plan.get('secondary_lock_authorized') is not secondary or plan.get('max_secondary_locks') not in ((12,60) if secondary else (0,)) or
        plan.get('secondary_disabled_confirmed') is not (not secondary and parameter not in DUTY_DESTROYERS) or plan.get('consumables_authorized') is not consumables):
        raise ValueError('formal secondary/consumable action scope differs')
    if 'combat_profile' in plan:
        validate_combat_profile(parameter,plan['combat_profile'])
    keys=plan.get('max_main_mode_keys',0)
    if type(keys) is not int or not 0<=keys<=min(plan.get('max_main_fire_events',0),plan['training_seconds']):
        raise ValueError('unbounded mode toggle quota')
    if keys and (parameter not in GUNBOATS or plan.get('allow_sap_mode') is not True
            or plan['combat_profile']['main_ammunition']!='CS'
            or plan.get('authorized_fire_modes')!=['salvo'] or not plan.get('firing_allowed')):
        raise ValueError('unbound main mode permission')
    if parameter in GUNBOATS and plan.get('max_main_fire_events',0)>200:
        from .training_profile import gunboat_budget
        if plan.get('open_water_default_events')!=gunboat_budget(plan['training_seconds']) or (
                plan['max_main_fire_events']!=plan['open_water_default_events'] or
                plan.get('max_main_fire_clicks')!=2*plan['max_main_fire_events']):
            raise ValueError('gunboat budget outside staged plan')
    if 'ship_depth_charge_ammo' in plan:
        from .knife_depth import equipped_for_coop
        depth=equipped_for_coop(parameter,plan.get('battle_binding'))
        if not knife or not consumables or not depth or plan['ship_depth_charge_ammo']!=depth.ammo:
            raise ValueError('ship depth charge authorization differs from bound co-op hull')
    if not shell_type(parameter,plan.get('initial_main_ammo_id')):
        raise ValueError('formal main shell not bound to battery')
    if plan.get('minimum_ready_guns')!=(gun_count(parameter) if args.shots and args.fire_mode=='salvo' else 1):
        raise ValueError('formal firing preference must match explicit shot mode')
    expected=validate_asymmetric_battle_binding(plan.get('battle_binding'),build=BUILD,map_name=(plan.get('battle_binding') or {}).get('mapName'),duty_mode=expected_mode(plan))
    validate_requested_identity(plan,parameter,expected)
    if expected!=plan['battle_binding']:raise ValueError('formal mode provenance changed')
    public=checked_public_map(plan.get('public_map'))
    if public['mapName']!=expected['mapName'] or digest(public)!=plan.get('public_map_sha256'):
        raise ValueError('frozen formal navigation map changed')
    identity=plan.get('battle_identity') or {}
    if (not identity.get('session') or type(identity.get('battle_serial')) is not int or identity['battle_serial']<1 or
        not supported_ship(identity.get('own_parameter_id')) or type(identity.get('own_entity_id')) is not int):
        raise ValueError('formal own/battle identity unavailable')
    ranges=plan.get('initial_weapon_range_observation') or {}
    proof=ranges.get('binding') or {};main=(ranges.get('ranges') or {}).get('main') or {}
    value=ranges.get('main_range_km')
    if (ranges.get('state')!='decoded_own_weapon_ranges' or digest(ranges)!=plan.get('initial_weapon_range_sha256') or
        type(value) not in (int,float) or not isfinite(value) or not 0<value<=100 or
        main.get('state')!='verified' or main.get('range_km')!=value or
        main.get('units_verified_by_same_frame_crosscheck') is not True or
        proof.get('capture_id')!=capture or proof.get('session')!=identity['session'] or
        proof.get('battle_serial')!=identity['battle_serial'] or proof.get('source_frame')!=identity.get('source_sequence') or
        proof.get('observed_at')!=identity.get('source_game_clock') or proof.get('build')!=BUILD or
        proof.get('own_ui_id')!=identity['own_entity_id'] or proof.get('own_parameter_id')!=identity['own_parameter_id']):
        raise ValueError('formal initial main weapon range proof or binding changed')
    motion=plan.get('motion_loadout') or {}
    if (motion.get('ship_parameter_id')!=identity['own_parameter_id'] or
            plan.get('motion_loadout_sha256')!=digest(motion)):
        raise ValueError('formal motion loadout lacks initial observation')
    FleetModels(motion)
    limits=plan.get('consumable_limits')
    caps=consumable_profile_limits(ASYMMETRIC,identity['own_parameter_id'])
    if not isinstance(limits,dict) or set(limits)!=set(caps):
        raise ValueError('exact named formal consumable limits required')
    for name,cap in caps.items():
        if type(limits[name]) is not int or not 0<=limits[name]<=cap:raise ValueError('formal consumable hard cap exceeded')
        if consumables:
            row=(plan.get('initial_consumable_observations') or {}).get(name,{})
            proof=row.get('binding') or {}
            if (limits[name]==0 and row.get('name')==name and row.get('state')=='consumable_observation_unavailable'
                    and row.get('reason')=='consumable_not_equipped' and row.get('eligible') is False):
                continue
            if (row.get('state')!=VALID_STATE or type(row.get('charges')) is not int or
                proof.get('charges')!=row['charges'] or proof.get('name')!=name or
                any(proof.get(k)!=v for k,v in consumable_identity(name,identity['own_parameter_id']).items()) or
                limits[name]!=bounded_charges(cap,proof) or proof.get('capture_id')!=capture or
                proof.get('context')!=[identity['session'],identity['battle_serial']] or proof.get('own_id')!=identity['own_entity_id'] or
                proof.get('source_frame')!=identity.get('source_sequence') or proof.get('battle_binding')!=expected or
                proof.get('ship_parameter_id')!=identity['own_parameter_id']):
                raise ValueError('formal consumable budget lacks initial dual-source binding: '+name)
        elif limits[name]!=0:raise ValueError('consumable budget without authorization')
    return public
