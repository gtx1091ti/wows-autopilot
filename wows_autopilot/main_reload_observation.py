"""Same-entity main reload progress; UI units need independent live validation."""
from math import isfinite
from .weapon_ui import decode_main_ui
from .ship_identity import reviewed_ui_ship


def decode_main_reload(frame, ui_schema, now_game, *, unit_validation=None, formal_ui=None):
    result = dict(state='reload_observation_unavailable', context=[frame.get('session'),frame.get('battle_serial')],
        own_id=(frame.get('own_ship') or {}).get('uiId'), source_frame=frame.get('sequence'),
        observed_at=frame.get('game_clock'), remaining_seconds_by_gun={}, progress_by_gun={},
        unit_semantics_verified=False, weapon_release_authorized=False)
    def fail(reason):
        return dict(result, state='reload_observation_unavailable', reason=reason,
                    remaining_seconds_by_gun={}, progress_by_gun={})
    def number(v):return type(v) in (int,float) and isfinite(v)
    stamp=result['observed_at']
    if not number(now_game) or not number(stamp) or not 0<=now_game-stamp<=.75:
        return fail('expired_or_invalid_observation')
    ui=decode_main_ui(frame,ui_schema)
    if ui['state']!='decoded_ui_observation' or not ui['guns'] or ui['missing']:
        return fail('own_main_battery_unbound')
    raw=frame.get('components',{}).get('global',{}).get('gun',[])
    rows={r['entity_id']:r['data'] for r in raw}
    for gun in ui['guns']:
        entity,identity=gun['ui_entity_id'],gun['ui_gun_id']
        observation=rows[entity].get('reload_progress') or {}
        if (observation.get('state')!='candidate_observation' or observation.get('entity_id')!=entity or
                observation.get('gun_id')!=identity or observation.get('binding')!='same_main_gun_ui_entity'):
            return fail('missing_or_mismatched_same_entity_progress')
        progress=observation.get('progress') or {}
        lo,hi,value=(progress.get(k) for k in ('min','max','value'))
        if not all(number(v) for v in (lo,hi,value)) or lo!=0 or not 0<=value<=hi or hi<=0:
            return fail('invalid_progress_range')
        # WORK, switching ammo, broken and disabled timers are different domains.
        if gun['state_name'] not in ('READY','RELOAD'):
            return fail('gun_not_in_supported_reload_state')
        remaining=0. if gun['state_name']=='READY' else hi-value
        result['progress_by_gun'][str(identity)]={'min':lo,'max':hi,'value':value,
            'remaining_ui_units':remaining,'state':gun['state_name'],'entity_id':entity}
    proof=unit_validation or {}
    parameter=(frame.get('own_ship',{}).get('parameter_binding') or {}).get('parameter_id')
    from .ship_identity import profile_matches
    verified=(profile_matches(parameter,proof.get('own_parameter_id'),ui['build']) and type(parameter) is int and parameter>0 and proof.get('live_verified') is True and proof.get('build')==ui['build'] and
        reviewed_ui_ship(frame,proof.get('own_parameter_id'),ui['build'],formal_ui) and isinstance(proof.get('evidence_path'),str) and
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
