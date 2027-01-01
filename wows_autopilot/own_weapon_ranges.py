"""Own live range values, crosschecked against same-frame native/minimap units."""
from .client_data import profile as client_profile
from math import isclose

from .world_state import component_rows, number


_KEYS = {'main':'artilleryMaxDist','secondary':'atbaMaxDist','torpedo':'torpedoMaxDist'}
_DISPLAY_SOURCE = 'assets/ui/13699633/gui/unbound2/pc/battle/minimap/markers/base_marker.unbound:396'


def _display_quantization_consistent(value, circle_km):
    # The local client formats range labels as round(currentValue*10)/10.
    # Only an actual one-decimal raw value gets this additional acceptance
    # path. Half-step ties are excluded because their tie rule is unverified.
    return (isclose(value*10,round(value*10),rel_tol=0.,abs_tol=1e-7) and
            abs(value-circle_km)<.05-1e-9)


def decode_own_weapon_ranges(world, frame, now_game):
    """Return per-weapon km only when owner, current frame and both values agree.

    These are observed effective ranges. They are not projectile-clearance,
    targeting, or input authority, and a missing range must not widen a policy.
    """
    result={'state':'own_weapon_ranges_unavailable','main_range_km':None,'secondary_range_km':None,
        'torpedo_range_km':None,'ranges':{},'source':'own_parameter_and_circle_crosschecked_with_native_minimap_length',
        'weapon_release_authorized':False,'source_update_times_available':False}
    def fail(reason):
        return dict(result,reason=reason)
    own=frame.get('own_ship') or {}
    payload=own.get('weapon_ranges') or {}
    if not isinstance(payload,dict):
        return fail('own_range_payload_unavailable')
    if (frame.get('schema')!=2 or frame.get('battle_started') is not True or
            str(frame.get('game_version','')).split(',')[-1].strip()!=client_profile.build() or
            (frame.get('session'),frame.get('battle_serial'),frame.get('sequence'),frame.get('game_clock')) !=
                (world.source_session,world.battle_serial,world.sequence,world.game_clock)):
        return fail('own_range_frame_context_or_build_mismatch')
    if (not number(now_game) or not number(world.game_clock) or not number(world.age_seconds) or
            not 0<=now_game-world.game_clock<=.75 or not 0<=world.age_seconds<=.75):
        return fail('own_range_frame_expired_or_future')
    typed=[s for s in world.ships if s.own]
    parameter=(own.get('parameter_binding') or {}).get('parameter_id')
    camera=component_rows(frame,'camera')
    self_rows=(frame.get('components') or {}).get('global',{}).get('selfVehicle',[])
    info=component_rows(frame,'battleInfo')
    if (type(world.own_id) is not int or own.get('uiId')!=world.own_id or type(parameter) is not int or
            len(typed)!=1 or typed[0].entity_id!=world.own_id or typed[0].parameter_id!=parameter or
            typed[0].alive is not True or type(own.get('alive')) not in (bool,int) or own['alive']!=1 or
            not number(typed[0].hp) or not number(typed[0].max_hp) or not 0<typed[0].hp<=typed[0].max_hp or
            len(camera)!=1 or camera[0].get('observing') is not False or
            type(camera[0].get('observedShipId')) is not int or
            camera[0]['observedShipId']!=(own.get('status') or {}).get('vehicle_id') or
            not isinstance(self_rows,list) or len(self_rows)!=1 or self_rows[0].get('entity_id')!=world.own_id or
            len(info)!=1 or info[0].get('isReplayPlaying') is not False):
        return fail('living_observed_own_range_owner_unavailable')
    capture=((frame.get('probe_sampling') or {}).get('capture_limits') or {}).get('id')
    if (not isinstance(capture,str) or not capture or payload.get('schema')!=1 or payload.get('state')!='observed' or
            payload.get('collection_complete') is not True or
            (payload.get('capture_id'),payload.get('session'),payload.get('battle_serial'),payload.get('source_frame'),
                payload.get('game_version'),payload.get('own_ui_id'),payload.get('own_parameter_id')) !=
            (capture,world.source_session,world.battle_serial,world.sequence,frame['game_version'],world.own_id,parameter)):
        return fail('own_range_payload_binding_or_collection_unavailable')
    if any(type(payload.get(k)) is not int for k in ('battle_serial','source_frame','own_ui_id','own_parameter_id')):
        return fail('own_range_payload_identity_type_mismatch')
    started,finished=payload.get('read_started_game_clock'),payload.get('read_finished_game_clock')
    if (not number(started) or not number(finished) or not world.game_clock<=started<=finished<=now_game or
            finished-started>.15 or now_game-started>.75):
        return fail('own_range_read_interval_stale_or_invalid')
    unit=world.native_unit_km
    conversion=frame.get('minimap_length_conversion') or {}
    samples=conversion.get('samples')
    if (not number(unit) or not 0<unit<=1 or conversion.get('source')!='ui.getLengthOnMiniMap' or
            not isinstance(samples,list) or not 2<=len(samples)<=8):
        return fail('same_frame_minimap_native_scale_required')
    ratios=[];lengths=set()
    for sample in samples:
        if not isinstance(sample,dict):
            return fail('invalid_minimap_length_sample')
        length,value=sample.get('world_length_native'),sample.get('minimap_length')
        if not number(length) or not number(value) or length<=0 or value<=0 or length in lengths:
            return fail('invalid_or_duplicate_minimap_length_sample')
        lengths.add(length);ratios.append(value/length)
    scale=sum(ratios)/len(ratios)
    if any(not isclose(ratio,scale,rel_tol=1e-4,abs_tol=1e-12) for ratio in ratios):
        return fail('nonlinear_or_inconsistent_minimap_native_scale')
    rows=payload.get('rows')
    if not isinstance(rows,list) or len(rows)>16 or any(not isinstance(row,dict) for row in rows):
        return fail('bounded_own_range_rows_required')
    ids=[row.get('ui_entity_id') for row in rows]
    if any(type(identity) is not int or identity<=0 for identity in ids) or len(set(ids))!=len(ids):
        return fail('own_range_entity_identity_ambiguous')
    for name,key in _KEYS.items():
        matches=[row for row in rows if row.get('parameter_key')==key]
        decoded={'state':'unavailable','range_km':None}
        if len(matches)!=1:
            decoded['reason']='missing_or_duplicate_own_range_key'
        else:
            row=matches[0];value,radius=row.get('current_value'),row.get('circle_radius')
            if (type(row.get('owner_id')) is not int or row['owner_id']!=world.own_id or row.get('parameter_id')!=key):
                decoded['reason']='own_range_parameter_owner_or_key_mismatch'
            elif not number(value) or not number(radius) or not 0<value<=100 or radius<=0:
                decoded['reason']='positive_bounded_own_range_values_required'
            else:
                km_from_circle=radius/scale*unit
                numeric_match=number(km_from_circle) and isclose(value,km_from_circle,rel_tol=.0025,abs_tol=.025)
                quantized_match=number(km_from_circle) and _display_quantization_consistent(value,km_from_circle)
                if not numeric_match and not quantized_match:
                    decoded.update(reason='parameter_circle_range_unit_disagreement',circle_derived_km=km_from_circle)
                else:
                    conservative=min(value,km_from_circle)
                    decoded.update(state='verified',range_km=conservative,circle_derived_km=km_from_circle,
                        ui_entity_id=row['ui_entity_id'],parameter_key=key,current_value=value,
                        circle_radius=radius,units_verified_by_same_frame_crosscheck=True,
                        range_selection='minimum_of_parameter_and_circle_derived_km',
                        consistency='numeric_crosscheck' if numeric_match else 'one_decimal_ui_quantization',
                        ui_quantization_consistent=quantized_match,
                        quantization_rule={'step_km':.1,'half_step_ties_accepted':False,
                            'source':_DISPLAY_SOURCE,'scope':'display precision; not a claim that every raw parameter is rounded'})
                    result[name+'_range_km']=conservative
        result['ranges'][name]=decoded
    result['binding']={'capture_id':capture,'session':world.source_session,'battle_serial':world.battle_serial,
        'source_frame':world.sequence,'observed_at':world.game_clock,'read_started_game_clock':started,
        'read_finished_game_clock':finished,'build':client_profile.build(),'own_ui_id':world.own_id,'own_parameter_id':parameter}
    result['conversion']={'minimap_per_native_unit':scale,'native_unit_km':unit,'sample_count':len(samples),
        'formula':'circle_radius / (minimap_length / world_length_native) * native_unit_km'}
    if any(result[name+'_range_km'] is not None for name in _KEYS):
        result['state']='decoded_own_weapon_ranges'
    else:
        result['reason']='no_own_weapon_range_passed_crosscheck'
    return result
