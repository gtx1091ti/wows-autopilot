"""Pure first-HUD observation marker; never grants input or starts a sampler."""
from .client_data import profile as client_profile
from datetime import datetime, timezone
from math import isfinite
from pathlib import PureWindowsPath

from .secondary_state import decode_secondary_state
from .ship_identity import supported_ship, DUTY_DESTROYERS
from .duty_plan import COOP, COOP_SOURCE, dock_matches, expected_mode, validate_requested_identity
from .training_profile import SHORT, FULL, ASYMMETRIC, validate_profile_capture
from .viewport_contract import validate_stage_client_mapping


_BATTLE_FIELDS=('battleType','battleTypeGameParamsId','mapName','scenario','isReplayPlaying')


def _number(value):
    return type(value) in (int,float) and isfinite(value)


def _utc(value):
    if isinstance(value,str):value=datetime.fromisoformat(value.replace('Z','+00:00'))
    if not isinstance(value,datetime):raise ValueError('hud_timestamp_unavailable')
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _limits(value):
    result=dict(value)
    if result.get('start_when')=='battle_active':result.pop('start_when')
    if result.get('purpose')=='field_capture':result.pop('purpose')
    return result


def _rows(frame,name):
    groups=(frame.get('components') or {}).get('global') or {}
    rows=groups.get(name)
    if not isinstance(rows,list) or any(not isinstance(row,dict) or not isinstance(row.get('data'),dict) for row in rows):
        return []
    return rows


def fill_empty_health(frame):
    """Complete only a missing own health pair from the same live UI entity."""
    if not isinstance(frame,dict):
        return
    own=frame.get('own_ship') or {}
    if not isinstance(own,dict) or own.get('health')!={} or own.get('alive')!=1:
        return
    binding=own.get('parameter_binding') or {}
    uid=own.get('uiId')
    if (type(uid) is not int or uid<=0 or binding.get('ui_id')!=uid
            or binding.get('parameter_id') not in DUTY_DESTROYERS):
        return
    components=frame.get('components') or {}
    cells=(components.get('visible_entities') or {}).get(str(uid)) or {}
    vehicle=(own.get('status') or {}).get('vehicle_id')
    identity=cells.get('vehicle') or {}
    rows=(components.get('global') or {}).get('selfVehicle') or []
    if (type(vehicle) is not int or vehicle<=0 or identity.get('id')!=vehicle
            or len(rows)!=1 or rows[0].get('entity_id')!=uid):
        return
    health=cells.get('health') or {}
    hp,maximum=health.get('value'),health.get('max')
    if (health.get('isAlive') is True and _number(hp) and _number(maximum)
            and 0<hp<=maximum):
        own['health']=dict(health=hp,maxHealth=maximum)
        own['health_source']='own_ui_health_same_frame'


def classify_hud_readiness(plan,frame,window_binding,now_utc):
    """Return ready+marker or an explicit waiting reason from supplied data.

    The host still validates authorization, budgets, source hashes and the
    current native window/focus. No catalog, file, window or game API is read.
    """
    result={'ready':False,'state':'waiting_for_hud','reasons':[],'marker':None,
        'gameplay_inputs_authorized':False,'input_sent':False,'sampling_started':False}
    try:
        if not isinstance(plan,dict) or not isinstance(frame,dict):raise ValueError('plan_or_frame_unavailable')
        profile=plan.get('training_profile',SHORT)
        if profile not in (SHORT,FULL,ASYMMETRIC):raise ValueError('unknown_battle_profile')
        capture=plan.get('capture_id');declared=plan.get('capture_limits')
        observed=(frame.get('probe_sampling') or {}).get('capture_limits')
        if not isinstance(declared,dict) or not isinstance(observed,dict):raise ValueError('capture_limits_unavailable')
        validate_profile_capture(profile,declared)
        validate_profile_capture(profile,observed)
        if not isinstance(capture,str) or not capture or declared.get('id')!=capture or _limits(observed)!=_limits(declared):
            raise ValueError('hud_capture_binding_mismatch')
        if plan.get('build')!=client_profile.build() or str(frame.get('game_version','')).split(',')[-1].strip()!=plan['build']:
            raise ValueError('hud_build_mismatch')
        if frame.get('schema')!=2 or frame.get('battle_started') is not True:raise ValueError('battle_hud_not_active')
        session,serial,sequence,game_clock=(frame.get(k) for k in ('session','battle_serial','sequence','game_clock'))
        if (not isinstance(session,str) or not session or type(serial) is not int or serial<1 or
                type(sequence) is not int or sequence<1 or not _number(game_clock) or game_clock<0):
            raise ValueError('hud_battle_or_source_identity_unavailable')
        now=_utc(now_utc);age=(now-_utc(frame.get('utc'))).total_seconds()
        if not 0<=age<=.75:raise ValueError('hud_frame_stale_or_future')
        info_rows=_rows(frame,'battleInfo')
        if len(info_rows)!=1:raise ValueError('unique_battle_information_required')
        info=info_rows[0]['data']
        if profile==ASYMMETRIC:
            bound=plan.get('battle_binding')
            mode=expected_mode(plan)
            if (not isinstance(bound,dict) or bound.get('build')!=plan['build'] or
                    type(bound.get('battleTypeGameParamsId')) is not int or
                    (mode==COOP and (bound.get('source')!=COOP_SOURCE or
                                     not dock_matches(bound.get('battleType'),bound['battleTypeGameParamsId'],COOP))) or
                    (mode!=COOP and (bound.get('source')!='local_GameParams_asymmetric_mode_map_scenario' or
                                     bound['battleTypeGameParamsId'] not in (4273843120,4266503088))) or
                    bound.get('isReplayPlaying') is not False or not bound.get('mapName') or not bound.get('scenario') or
                    any(key not in info or info[key]!=bound.get(key) or type(info[key]) is not type(bound.get(key)) for key in _BATTLE_FIELDS)):
                raise ValueError('hud_formal_battle_binding_mismatch')
        elif (info.get('battleType')!='TrainingBattle' or info.get('mapName')!='IDS_SPACES/00_CO_OCEAN' or
                  info.get('scenario')!='ST_Test' or info.get('isReplayPlaying') is not False):
            raise ValueError('hud_training_map_or_scenario_mismatch')
        own=frame.get('own_ship') or {};own_id=own.get('uiId');parameter=(own.get('parameter_binding') or {}).get('parameter_id')
        if profile==ASYMMETRIC:validate_requested_identity(plan,parameter,bound)
        health=own.get('health') or {};hp,maximum=health.get('health'),health.get('maxHealth')
        vehicle=(own.get('status') or {}).get('vehicle_id')
        valid_ship=supported_ship(parameter) if profile==ASYMMETRIC else type(parameter) is int and parameter==4074714928
        if (type(own_id) is not int or own_id<=0 or not valid_ship or
                type(own.get('alive')) not in (bool,int) or own['alive']!=1 or
                not _number(hp) or not _number(maximum) or not 0<hp<=maximum or
                type(vehicle) is not int or vehicle<=0):
            raise ValueError('living_own_schlieffen_hud_unavailable')
        own_binding=own.get('parameter_binding') or {}
        if 'ui_id' in own_binding and own_binding['ui_id']!=own_id:raise ValueError('own_parameter_ui_identity_mismatch')
        camera_rows,self_rows=_rows(frame,'camera'),_rows(frame,'selfVehicle')
        if len(camera_rows)!=1 or len(self_rows)!=1 or type(self_rows[0].get('entity_id')) is not int or self_rows[0]['entity_id']!=own_id:
            raise ValueError('own_camera_or_self_vehicle_binding_unavailable')
        camera=camera_rows[0]['data']
        if (camera.get('observing') is not False or camera.get('isTactical') is not False or
                camera.get('isAnimating') is not False or type(camera.get('observedShipId')) is not int or
                camera['observedShipId']!=vehicle):
            raise ValueError('own_playable_camera_not_ready')
        if (type(getattr(window_binding,'hwnd',None)) is not int or window_binding.hwnd<=0 or
                type(getattr(window_binding,'pid',None)) is not int or window_binding.pid<=0 or
                not isinstance(getattr(window_binding,'executable',None),str) or
                PureWindowsPath(window_binding.executable).name.lower()!='worldofwarships64.exe'):
            raise ValueError('game_window_binding_unavailable')
        viewport=validate_stage_client_mapping(frame,window_binding)
        identity=plan.get('battle_identity')
        if profile==ASYMMETRIC and not isinstance(identity,dict):raise ValueError('formal_original_battle_identity_required')
        if identity is not None:
            if (not isinstance(identity,dict) or
                    (session,serial,own_id,parameter)!=(identity.get('session'),identity.get('battle_serial'),
                        identity.get('own_entity_id'),identity.get('own_parameter_id')) or
                    (window_binding.hwnd,window_binding.pid)!=(identity.get('hwnd'),identity.get('pid')) or
                    not isinstance(identity.get('executable'),str) or
                    PureWindowsPath(window_binding.executable)!=PureWindowsPath(identity['executable']) or
                    type(identity.get('source_sequence')) is not int or sequence<identity['source_sequence'] or
                    not _number(identity.get('source_game_clock')) or game_clock<identity['source_game_clock']):
                raise ValueError('hud_original_battle_window_or_source_mismatch')
        cruise=[row['data'] for row in _rows(frame,'cruise')]
        controls=[]
        for kind,low,high in ((0,-1,4),(1,-2,2)):
            rows=[row for row in cruise if type(row.get('type')) is int and row['type']==kind]
            if (len(rows)!=1 or type(rows[0].get('state')) is not int or not low<=rows[0]['state']<=high or
                    not _number(rows[0].get('value'))):
                raise ValueError('actual_telegraph_or_rudder_hud_unavailable')
            controls.append(rows[0])
        expected=plan.get('secondary_lock_authorized')
        if type(expected) is not bool:raise ValueError('declared_initial_secondary_state_required')
        destroyer=profile==ASYMMETRIC and parameter in DUTY_DESTROYERS
        secondary={} if destroyer else decode_secondary_state(frame)
        actual=secondary.get('enabled')
        recoverable=profile==ASYMMETRIC and expected and actual is False
        if not destroyer and (secondary.get('state')!='decoded_secondary_state' or (actual is not expected and not recoverable)):
            raise ValueError('observed_secondary_state_not_ready')
        marker={'observed_hud':True,'source':'structured_current_frame_hud_readiness',
            'independently_visually_observed':False,'capture_id':capture,'session':session,'battle_serial':serial,
            'source_sequence':sequence,'source_game_clock':game_clock,'source_utc':frame['utc'],
            'utc':now.isoformat(),'frame_age_seconds':age,'hwnd':window_binding.hwnd,'pid':window_binding.pid,
            'executable':window_binding.executable,'own_entity_id':own_id,'own_parameter_id':parameter,
            'map_name':info['mapName'],'scenario':info['scenario'],'viewport':viewport,
            'controls':{'telegraph':controls[0]['state'],'rudder':controls[1]['state'],
                'speed_value':controls[0]['value'],'rudder_value':controls[1]['value']},
            'secondary_on_observed':actual,'secondary_off_observed':actual is False,
            'secondary_not_applicable':destroyer,
            'secondary_restore_pending':recoverable,
            'native_window_revalidation_required':True,'gameplay_inputs_authorized':False}
        return dict(result,ready=True,state='hud_ready',marker=marker)
    except (ValueError,TypeError,KeyError,AttributeError) as error:
        reason=str(error) or 'hud_observation_incomplete'
        return dict(result,reasons=[reason],reason=reason)
