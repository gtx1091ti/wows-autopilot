"""Decode a same-callback own-weapon domain without refreshing the world clock.

The returned weapon_frame is only a compatibility view for reviewed UI/lock/
ranging decoders. Its global identity and game_clock remain those of the full
frame. It must never be passed to WorldBuilder as a new battlefield observation.
"""
from .client_data import profile as client_profile
from copy import deepcopy
from math import isclose

from .aim_feedback import extract_query
from .world_state import component_rows, number, vector
from .weapon_ui import decode_main_ui


FAST_STATE = 'decoded_fast_weapon_observation'
WAIT_STATE = 'waiting_for_fast_weapon_observation'
WEAPON_COMPONENTS = ('selfVehicle', 'camera', 'aimAssist', 'aimLock', 'gun', 'gunTarget', 'weapon', 'stage')


def waiting(*reasons):
    return {'state': WAIT_STATE, 'reasons': list(reasons), 'input_sent': False,
            'weapon_release_authorized': False, 'full_frame_weapon_fallback_allowed': False}


def decode_fast_weapon_observation(reply, world, frame, target_id, now_game, *,
                                   capture_id, ui_schema, lock_decoder,
                                   ranging_semantics, ammo_id):
    """Expected missing/stale weapon data waits; foreign identity is an error."""
    own = frame.get('own_ship') or {}
    context = (world.source_session, world.battle_serial)
    if ((frame.get('session'), frame.get('battle_serial'), frame.get('sequence'), frame.get('game_clock')) !=
            (*context, world.sequence, world.game_clock)):
        raise ValueError('fast weapon world/frame context mismatch')
    if not isinstance(capture_id, str) or not capture_id or (frame.get('probe_sampling', {}).get('capture_limits') or {}).get('id') != capture_id:
        raise ValueError('fast weapon capture binding missing or mismatched')
    if reply is None:
        return waiting('fast_weapon_reply_missing')
    if (reply.get('capture_id'), reply.get('session'), reply.get('battle_serial')) != (capture_id, *context):
        raise ValueError('foreign fast weapon reply capture/battle')
    if tuple(reply.get('context', ())) != (*context, target_id):
        return waiting('projection_target_context_changed')
    payload = reply.get('own_weapon')
    if not isinstance(payload, dict):
        return waiting('own_weapon_payload_missing')
    projection = reply.get('projection') or {}
    request_id = projection.get('request_id')
    if ((payload.get('capture_id'), payload.get('session'), payload.get('battle_serial')) != (capture_id, *context) or
            payload.get('request_id') != request_id or not isinstance(request_id, str) or not request_id or
            type(payload.get('projection_tick')) is not int or payload['projection_tick'] != reply.get('projection_tick') or
            type(payload.get('source_frame')) is not int or payload['source_frame'] != reply.get('source_frame')):
        raise ValueError('foreign or mismatched fast weapon packet identity')
    if payload.get('schema') != 1 or payload.get('state') != 'observed':
        return waiting('own_weapon_unavailable', str(payload.get('reason', '')))
    build = str(frame.get('game_version', '')).split(',')[-1]
    if str(payload.get('game_version', '')).split(',')[-1] != build or not client_profile.calibrated(build,ui_schema.get('build')):
        raise ValueError('fast weapon build mismatch')
    fast_own = payload.get('own_ship') or {}
    parameter = (own.get('parameter_binding') or {}).get('parameter_id')
    if (type(own.get('uiId')) is not int or world.own_id != own['uiId'] or
            (payload.get('own_ui_id'), fast_own.get('uiId')) != (own['uiId'], own['uiId']) or
            (payload.get('own_parameter_id'), (fast_own.get('parameter_binding') or {}).get('parameter_id')) != (parameter, parameter) or
            fast_own.get('teamId') != own.get('teamId') or
            (fast_own.get('status') or {}).get('vehicle_id') != (own.get('status') or {}).get('vehicle_id')):
        raise ValueError('fast weapon own ship identity mismatch')
    if type(fast_own.get('alive')) not in (bool, int) or fast_own.get('alive') != 1:
        return waiting('fast_own_ship_not_alive')
    reference = projection.get('target_reference') or {}
    if reference.get('state') != 'observed' or reference.get('target_ui_id') != target_id:
        return waiting('same_callback_target_reference_unavailable')
    stamps = [reply.get('game_clock'), projection.get('projection_game_clock'),
              reference.get('read_started_game_clock'), reference.get('read_finished_game_clock'),
              payload.get('read_started_game_clock'), payload.get('read_finished_game_clock')]
    if not number(now_game) or not all(number(t) for t in stamps):
        return waiting('invalid_fast_weapon_timestamps')
    callback, geometry_start, target_start, target_end, started, ended = stamps
    if (not callback <= geometry_start <= target_start <= target_end or not callback <= started <= ended or
            max(target_end, ended)-min(geometry_start, started) > .05 or
            not 0 <= now_game-started <= .15 or max(target_end, ended) > now_game):
        return waiting('fast_weapon_stale_or_noncoherent_read_interval')
    control = fast_own.get('fire_control') or {}
    selected = (control.get('selected_ammo_ids') or {}).get('main')
    ammo = (control.get('ammo_parameters') or {}).get('main') or {}
    if selected != ammo_id or ammo.get('id') != ammo_id:
        return waiting('fast_main_ammunition_changed_or_unbound')
    components = payload.get('components') or {}
    globals_ = components.get('global') or {}
    if any(not isinstance(globals_.get(name), list) for name in WEAPON_COMPONENTS):
        return waiting('fast_weapon_components_incomplete')
    cameras = component_rows(payload, 'camera')
    ref_camera = reference.get('camera') or {}
    if (len(cameras) != 1 or cameras[0].get('isBinocular') is not True or cameras[0].get('isAnimating') is not False or
            cameras[0].get('observing') is not False or cameras[0].get('isTactical') is not False or
            any(cameras[0].get(k) != ref_camera.get(k) for k in ('isBinocular', 'isAnimating', 'observing', 'isTactical')) or
            any(not number(cameras[0].get(k)) or not number(ref_camera.get(k)) or
                not isclose(cameras[0][k], ref_camera[k], rel_tol=0., abs_tol=1e-6) for k in ('yaw', 'frustumAngle'))):
        return waiting('fast_weapon_camera_does_not_match_projection')
    visible = payload.get('visible_ships')
    entities = components.get('visible_entities')
    if (payload.get('target_snapshot_complete') is not True or not isinstance(visible, list) or len(visible) > 64 or
            payload.get('visible_hostile_count') != len(visible) or not isinstance(entities, dict)):
        return waiting('fast_lock_candidate_snapshot_incomplete')
    ids = set()
    for ship in visible:
        identity = ship.get('uiId')
        flags = (entities.get(str(identity), {}).get('target') or {}).get('flags')
        if (type(identity) is not int or identity in ids or ship.get('alive') not in (True, 1) or
                ship.get('teamId') == own.get('teamId') or type(flags) is not int or flags < 0):
            return waiting('invalid_fast_lock_candidate_snapshot')
        ids.add(identity)
    if target_id not in ids:
        return waiting('target_no_longer_visible_in_fast_weapon_domain')
    target_flags = entities[str(target_id)]['target']['flags']
    if (reference.get('target') or {}).get('flags') != target_flags:
        return waiting('target_lock_changed_within_callback')
    # Preserve the original full-frame identity/clock. Only these explicitly
    # named domains are replaced, with their own timestamp carried separately.
    weapon_frame = deepcopy(frame)
    weapon_frame['own_ship'] = dict(deepcopy(own), **deepcopy(fast_own))
    weapon_frame['components']['global'].update({name: deepcopy(globals_[name]) for name in WEAPON_COMPONENTS})
    weapon_frame['visible_ships'] = deepcopy(visible)
    weapon_frame['components']['visible_entities'] = deepcopy(entities)
    weapon_frame['fast_weapon_observed_at'] = started
    ui = decode_main_ui(weapon_frame, ui_schema)
    if ui.get('state') != 'decoded_ui_observation' or ui.get('missing'):
        return waiting('fast_main_ui_unavailable', *ui.get('missing', []))
    lock = lock_decoder.observe(weapon_frame) if lock_decoder is not None else None
    if lock is None or not lock.semantics_verified or lock.target_id != target_id or lock.context != context[0]+'/'+str(context[1]):
        return waiting('fast_main_lock_not_verified_for_selected_target')
    query = extract_query(weapon_frame, target_id, lock.target_id, ranging_semantics=ranging_semantics)
    if query['query'] is None:
        return waiting('fast_ranging_pair_unavailable', *query.get('missing', []))
    flight = query['query'].flight_time_game_s
    hoop = control.get('hoop') or {}
    if not .1 <= flight <= 15 or vector(hoop.get('hitPos'), ('x', 'y', 'z')) is None:
        return waiting('fast_ranging_pair_invalid')
    identity = request_id+'/'+str(payload['projection_tick'])
    release = {'schema': 1, 'domain': 'own_weapon_fast', 'observation_id': identity,
        'capture_id': capture_id, 'context': list(context), 'target_id': target_id,
        'own_id': own['uiId'], 'own_parameter_id': parameter, 'full_source_frame': world.sequence,
        'source_frame': payload['source_frame'], 'projection_tick': payload['projection_tick'], 'request_id': request_id,
        'observed_at': started, 'read_finished_at': ended, 'geometry_read_started_at': geometry_start,
        'target_read_finished_at': target_end, 'ammo_id': ammo_id, 'flight_time_s': flight,
        'hoop': deepcopy(hoop), 'source_update_times_verified': False}
    ui.update(weapon_observation_id=identity, weapon_observed_at=started,
              weapon_target_id=target_id,weapon_capture_id=capture_id,
              source_projection_tick=payload['projection_tick'], weapon_observation_domain='own_weapon_fast')
    return {'state': FAST_STATE, 'weapon_frame': weapon_frame, 'ui': ui, 'lock': lock,
        'flight_time_s': flight, 'observed_at': started, 'read_finished_at': ended,
        'capture_id': capture_id, 'context': list(context), 'own_id': own['uiId'],
        'own_parameter_id': parameter, 'target_id': target_id, 'source_frame': payload['source_frame'],
        'projection_tick': payload['projection_tick'], 'request_id': request_id,
        'release_observation': release, 'weapon_release_authorized': False,
        'full_frame_weapon_fallback_allowed': False}


def release_observation_matches(observation, world, frame, target_id, now_game, *, reply=None, ammo_id=None):
    """Recheck the JSON-safe release binding when consuming prepared data."""
    if not isinstance(observation, dict):
        return False
    identity = (world.source_session, world.battle_serial)
    if (observation.get('schema') != 1 or observation.get('domain') != 'own_weapon_fast' or
            tuple(observation.get('context', ())) != identity or observation.get('target_id') != target_id or
            observation.get('own_id') != world.own_id or observation.get('full_source_frame') != world.sequence or
            observation.get('capture_id') != (frame.get('probe_sampling', {}).get('capture_limits') or {}).get('id') or
            observation.get('own_parameter_id') != ((frame.get('own_ship') or {}).get('parameter_binding') or {}).get('parameter_id') or
            ammo_id is not None and observation.get('ammo_id') != ammo_id):
        return False
    started, ended = observation.get('observed_at'), observation.get('read_finished_at')
    if not number(started) or not number(ended) or not started <= ended <= now_game or not 0 <= now_game-started <= .15:
        return False
    if reply is not None:
        projection = reply.get('projection') or {}
        if (observation.get('projection_tick') != reply.get('projection_tick') or
                observation.get('request_id') != projection.get('request_id') or
                observation.get('geometry_read_started_at') != projection.get('projection_game_clock')):
            return False
    return True
