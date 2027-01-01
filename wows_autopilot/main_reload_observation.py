"""Same-entity main reload progress; UI units need independent live validation."""
from .client_data import profile as client_profile
from math import isfinite
from .weapon_ui import decode_main_ui
from .ship_identity import reviewed_ui_ship


def decode_main_reload(frame, ui_schema, now_game, *, unit_validation=None, formal_ui=None, fast_ui=None,
                       pending_gun_ids=()):
    result = dict(state='reload_observation_unavailable', context=[frame.get('session'),frame.get('battle_serial')],
        own_id=(frame.get('own_ship') or {}).get('uiId'), source_frame=frame.get('sequence'),
        observed_at=frame.get('game_clock'), remaining_seconds_by_gun={}, progress_by_gun={},
        unit_semantics_verified=False, weapon_release_authorized=False)
    def fail(reason):
        return dict(result, state='reload_observation_unavailable', reason=reason,
                    remaining_seconds_by_gun={}, progress_by_gun={})
    def number(v):return type(v) in (int,float) and isfinite(v)
    if fast_ui is not None:
        # Only a validated fast weapon reply can supply this time. The
        # world, navigation and order leases keep their original clocks.
        stamp=frame.get('fast_weapon_observed_at')
        if (not isinstance(fast_ui,dict) or not number(stamp) or stamp!=fast_ui.get('weapon_observed_at')
                or fast_ui.get('weapon_observation_domain')!='own_weapon_fast'
                or fast_ui.get('source_frame')!=frame.get('sequence')
                or fast_ui.get('weapon_own_id')!=result['own_id']
                or not fast_ui.get('weapon_observation_id')):
            return fail('fast_reload_binding_mismatch')
        result.update(observed_at=stamp,weapon_observation_id=fast_ui['weapon_observation_id'])
    stamp=result['observed_at']
    if not number(now_game) or not number(stamp) or not 0<=now_game-stamp<=(.15 if fast_ui is not None else .75):
        return fail('expired_or_invalid_observation')
    ui=fast_ui if fast_ui is not None else decode_main_ui(frame,ui_schema)
    if ui['state']!='decoded_ui_observation' or not ui['guns'] or ui['missing']:
        return fail('own_main_battery_unbound')
    if (ui.get('own_parameter_id')!=((frame.get('own_ship') or {}).get('parameter_binding') or {}).get('parameter_id')
            or ui.get('context')!=str(frame.get('session'))+'/'+str(frame.get('battle_serial'))):
        return fail('own_main_battery_unbound')
    for gun in ui['guns']:
        entity,identity=gun['ui_entity_id'],gun['ui_gun_id']
        progress=gun.get('reload_sample')
        if not progress:
            # The already issued bank can briefly have no progress bar.
            # Do not invent an ETA for it or drop the other fast clocks.
            if (fast_ui is not None and identity in pending_gun_ids
                    and gun['state_name'] in ('READY','RELOAD')):
                result.setdefault('omitted_pending_guns',[]).append(identity)
                continue
            return fail('missing_or_mismatched_same_entity_progress')
        hi,value=progress['max'],progress['value']
        # WORK, switching ammo, broken and disabled timers are different domains.
        if gun['state_name'] not in ('READY','RELOAD'):
            return fail('gun_not_in_supported_reload_state')
        remaining=0. if gun['state_name']=='READY' else hi-value
        result['progress_by_gun'][str(identity)]={'min':0,'max':hi,'value':value,
            'remaining_ui_units':remaining,'state':gun['state_name'],'entity_id':entity}
    if not result['progress_by_gun']:
        return fail('missing_or_mismatched_same_entity_progress')
    proof=unit_validation or {}
    parameter=(frame.get('own_ship',{}).get('parameter_binding') or {}).get('parameter_id')
    from .ship_identity import profile_matches
    verified=(profile_matches(parameter,proof.get('own_parameter_id'),proof.get('build')) and type(parameter) is int and parameter>0 and proof.get('live_verified') is True and client_profile.calibrated(ui['build'],proof.get('build')) and
        reviewed_ui_ship(frame,proof.get('own_parameter_id'),proof.get('build'),formal_ui) and isinstance(proof.get('evidence_path'),str) and
        bool(proof['evidence_path']) and number(proof.get('seconds_per_unit')) and proof['seconds_per_unit']>0 and
        proof.get('semantics')=='same_main_gun_progress_max_minus_value')
    result['state']='decoded_reload_observation' if verified else 'reload_progress_candidate'
    if verified:
        result['remaining_seconds_by_gun']={k:v['remaining_ui_units']*proof['seconds_per_unit']
            for k,v in result['progress_by_gun'].items()}
        result['unit_semantics_verified']=True
        result['unit_validation_evidence']=proof['evidence_path']
        result['unit_reference_parameter_id']=proof['own_parameter_id']
    return result
