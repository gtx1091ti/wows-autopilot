"""Audit captured fire-control fields and trial identity; no live inputs.

Passing structural checks prepares evidence for review, never upgrades firing
permission, lock semantics, ballistic accuracy or full unattended readiness.
"""
from collections import Counter
from math import hypot,sqrt
from .world_state import component_rows,number,vector
from .weapon_ui import decode_reference_ui, observed_weapon_mode
from .ranging_validation import assess_ranging


def inspect_capture(frames,schema,*,capture_id,ship_parameter_id,allowed_ammo_ids,pause_status=None,actions=()):
    if not capture_id or not allowed_ammo_ids:raise ValueError('trial and allowed main-ammo identities required')
    frames=list(frames);issues=[];missing=Counter();records=[];indexed={};contexts=set()
    last_sequence=last_clock=last_wall=last_sample=None
    for position,frame in enumerate(frames):
        reasons=[];sequence=frame.get('sequence');clock=frame.get('game_clock')
        session=frame.get('session');serial=frame.get('battle_serial')
        if not isinstance(session,str) or not session or type(serial) is not int:issues.append('invalid_battle_context')
        else:contexts.add((session,serial))
        if type(sequence) is not int or (last_sequence is not None and sequence<=last_sequence):issues.append('duplicate_or_out_of_order_sequence')
        else:indexed[sequence]=frame;last_sequence=sequence
        if not number(clock) or (last_clock is not None and clock<=last_clock):issues.append('nonadvancing_game_clock')
        else:last_clock=clock
        sampling=frame.get('probe_sampling') or {};limits=sampling.get('capture_limits') or {}
        wall=sampling.get('capture_elapsed_wall_seconds');sample=sampling.get('capture_samples_before_frame')
        seconds=limits.get('wall_seconds');maximum_samples=limits.get('samples')
        if (limits.get('id')!=capture_id or frame.get('field_config_revision')!=capture_id or
            not number(limits.get('wall_seconds')) or not 0<limits['wall_seconds']<=90 or
            type(limits.get('samples')) is not int or not 1<=limits['samples']<=180):issues.append('capture_identity_or_limits')
        if not number(wall) or not number(seconds) or not 0<=wall<seconds or (last_wall is not None and wall<last_wall):issues.append('invalid_capture_wall_time')
        else:last_wall=wall
        if type(sample) is not int or type(maximum_samples) is not int or not 0<=sample<maximum_samples or (last_sample is not None and sample<=last_sample):issues.append('invalid_capture_sample_counter')
        else:last_sample=sample
        own=frame.get('own_ship') or {};control=own.get('fire_control') or {};hoop=control.get('hoop') or {}
        if str(frame.get('game_version','')).split(',')[-1]!=schema['build']:issues.append('wrong_client_build')
        info=component_rows(frame,'battleInfo')
        if len(info)!=1 or info[0].get('battleType')!='TrainingBattle' or frame.get('battle_started') not in (True,1):issues.append('not_active_training_battle')
        if own.get('parameter_binding',{}).get('parameter_id')!=ship_parameter_id:issues.append('wrong_own_ship')
        ui=decode_reference_ui(frame,schema)
        if ui['state']!='decoded_ui_observation' or ui['missing']:reasons.append('own_main_ui_binding')
        ammo=control.get('selected_ammo_ids',{}).get('main');params=control.get('ammo_parameters',{}).get('main',{})
        if type(ammo) is not int or ammo not in allowed_ammo_ids or params.get('id')!=ammo:reasons.append('main_ammo_identity')
        times=component_rows(frame,'aimAssist')
        for name in ('selfVehicle','aimAssist'):
            rows=frame.get('components',{}).get('global',{}).get(name,[])
            if not isinstance(rows,list) or len(rows)!=1 or rows[0].get('entity_id')!=own.get('uiId'):reasons.append(name+'_owner')
        if observed_weapon_mode(frame,allow_legacy=True)!=schema['weapon_types']['ARTILLERY']:reasons.append('main_weapon_selected')
        flight=times[0].get('collisionTime') if len(times)==1 else None
        if not number(flight) or flight<=0:reasons.append('positive_flight_time')
        gun=vector(hoop.get('gunPos'),('x','y','z'));hit=vector(hoop.get('hitPos'),('x','y','z'))
        direction=vector(hoop.get('gunDir'),('x','y','z'));unit=frame.get('world_units',{}).get('native_unit_meters')
        if gun is None:reasons.append('gun_position_3d')
        if hit is None:reasons.append('hit_position_3d')
        if direction is None or sum(v*v for v in direction)<=0:reasons.append('gun_direction_3d')
        if not number(unit) or unit<=0:reasons.append('world_unit_scale')
        if hoop.get('isReady') not in (True,1):reasons.append('ranging_not_ready')
        missing.update(reasons)
        record={'record_index':position,'sequence':sequence,'complete_query_fields':not reasons,'missing':reasons,
                'main_lock_candidate_ids':ui.get('main_lock_candidate_ids',[]),'ready_gun_ids':ui.get('ready_ui_gun_ids',[])}
        record['ranging_consistency']=assess_ranging(frame)
        if not reasons:
            record.update(ammo_id=ammo,flight_seconds=flight,gun_position_native=gun,hit_position_native=hit,
                          range_from_gun_km=hypot(hit[0]-gun[0],hit[2]-gun[2])*unit/1000,
                          gun_direction_length=sqrt(sum(v*v for v in direction)),native_unit_meters=unit)
        records.append(record)
    if len(contexts)!=1:issues.append('capture_spans_battles_or_sessions')
    if not frames or len(frames)>180:issues.append('record_count_outside_trial_limit')
    context=next(iter(contexts)) if len(contexts)==1 else None
    pause=pause_status or {};limits=pause.get('capture_limits') or {};count=pause.get('captured_samples')
    pause_bound=(context is not None and pause.get('session')==context[0] and pause.get('state')=='paused' and
                 pause.get('sampling_active') is False and limits.get('id')==capture_id and
                 type(count) is int and last_sample is not None and last_sample<count<=180)
    by_sequence={r['sequence']:r for r in records if type(r['sequence']) is int}
    transitions=[]
    for action in actions:
        before=by_sequence.get(action.get('before_sequence'));after=by_sequence.get(action.get('after_sequence'))
        expected=action.get('expected_after_target_id')
        valid=(action.get('kind')=='main_lock_toggle' and action.get('key')=='X' and action.get('modifiers')==[] and
               isinstance(action.get('source'),str) and bool(action['source']) and (expected is None or type(expected) is int) and context is not None and
               action.get('context')==context[0]+'/'+str(context[1]) and before is not None and after is not None and
               before['sequence']<after['sequence'] and before['complete_query_fields'] and after['complete_query_fields'] and
               before['main_lock_candidate_ids']!=after['main_lock_candidate_ids'] and
               after['main_lock_candidate_ids']==([] if expected is None else [expected]))
        transitions.append({'action':action,'observed_pair_matches_logged_action':bool(valid)})
    complete=[r for r in records if r['complete_query_fields']]
    consistent=[r for r in complete if r['ranging_consistency']['consistent']]
    span=max((r['range_from_gun_km'] for r in consistent),default=0)-min((r['range_from_gun_km'] for r in consistent),default=0)
    return {'capture_id':capture_id,'records':records,'protocol_issues':sorted(set(issues)),
            'missing_field_counts':dict(missing),'complete_query_records':len(complete),'observed_range_span_km':span,
            'consistent_query_records':len(consistent),'ranging_consistency_states':dict(Counter(r['ranging_consistency']['state'] for r in records)),
            'pause_ack_bound_to_capture':pause_bound,'controlled_lock_pairs':transitions,
            'ready_for_field_review':not issues and len(complete)>=3 and pause_bound,
            'trial_steps_supported':not issues and len(consistent)>=3 and span>=1 and pause_bound and any(t['observed_pair_matches_logged_action'] for t in transitions),
            'main_lock_semantics_verified':False,'ballistic_accuracy_verified':False,
            'weapon_release_authorized':False,'game_inputs_sent':0,
            'limitations':['action-log correlation still requires review of controlled target selection',
                           'multiple ranges test field coverage, not actual shell impact accuracy',
                           'probe pause acknowledgment is not an independent filesystem/process stop witness']}
