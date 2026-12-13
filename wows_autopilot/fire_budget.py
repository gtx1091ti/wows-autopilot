"""Distinguish firing events from physical mouse-down allowance."""
import json
from .training_profile import SHORT,FULL,training_profile_limits,validate_profile_capture


def requested_clicks(record):
    if not isinstance(record,dict):raise ValueError('fire reservation must be a record')
    mode=record.get('fire_mode','single')
    if mode not in ('single','salvo'):raise ValueError('unknown fire reservation mode')
    clicks=record.get('requested_clicks',2 if mode=='salvo' else 1)
    if type(clicks) is not int or clicks!=(2 if mode=='salvo' else 1):raise ValueError('fire mode/click budget mismatch')
    return clicks


def reserved_clicks(ledger):
    if not isinstance(ledger,dict) or not isinstance(ledger.get('reservations'),list):raise ValueError('invalid fire ledger')
    return sum(requested_clicks(r) for r in ledger['reservations'])


def validate_trial_fire_scope(plan,event_count,fire_mode,legacy_event_ceiling,*,profile=SHORT):
    caps=training_profile_limits(profile)
    if plan.get('training_profile',SHORT)!=profile:raise ValueError('fire scope training profile differs')
    if profile==FULL:
        if plan.get('full_battle_training_authorized') is not True:raise ValueError('full battle fire profile requires explicit authority')
        validate_profile_capture(profile,plan.get('capture_limits') or {})
    if type(legacy_event_ceiling) is not int or not 0<=legacy_event_ceiling<=caps['max_fire_events']:
        raise ValueError('event ceiling exceeds training profile')
    if plan.get('live_tests_paused_by_user'):raise ValueError('live tests paused by user')
    if type(event_count) is not int or event_count<0 or event_count>legacy_event_ceiling:raise ValueError('bounded fire event allowance required')
    clicks=event_count*requested_clicks({'fire_mode':fire_mode})
    modes=plan.get('authorized_fire_modes',['single'])
    if fire_mode not in modes:raise ValueError('requested fire mode not in reviewed trial scope')
    maximum=plan.get('max_main_fire_clicks',0)
    if type(maximum) is not int or not 0<=maximum<=caps['max_clicks']:raise ValueError('bounded physical click allowance required')
    maximum_events=plan.get('max_main_fire_events',legacy_event_ceiling)
    if type(maximum_events) is not int or not 0<=maximum_events<=legacy_event_ceiling:raise ValueError('bounded event allowance required')
    if event_count>maximum_events or clicks>maximum or event_count and not plan.get('firing_allowed'):
        raise ValueError('requested fire events exceed physical input allowance')
    return {'fire_mode':fire_mode,'requested_events':event_count,'requested_clicks':clicks,
            'maximum_events':maximum_events,'maximum_clicks':maximum}


def reserve_profiled_shot(path,record,maximum,*,maximum_clicks,capture_id,profile=SHORT):
    """Durable whole-event reservation; never refund partial or rejected IO."""
    caps=training_profile_limits(profile)
    if (not isinstance(capture_id,str) or not capture_id or type(maximum) is not int or
        not 1<=maximum<=caps['max_fire_events'] or type(maximum_clicks) is not int or
        not 1<=maximum_clicks<=caps['max_clicks']):
        raise ValueError('bound profile event/click budget required')
    binding={'capture_id':capture_id,'training_profile':profile,
             'maximum_events':maximum,'maximum_clicks':maximum_clicks}
    ledger=json.loads(path.read_text(encoding='utf8')) if path.exists() else dict(binding,reservations=[])
    if (not isinstance(ledger,dict) or any(ledger.get(k)!=v for k,v in binding.items()) or
        not isinstance(ledger.get('reservations'),list)):
        raise ValueError('durable fire ledger binding or budget changed')
    clicks=requested_clicks(record)
    if len(ledger['reservations'])>=maximum or reserved_clicks(ledger)+clicks>maximum_clicks:
        raise ValueError('capture fire budget exhausted')
    ledger['reservations'].append(dict(record,requested_clicks=clicks,fire_mode=record.get('fire_mode','single')))
    temporary=path.with_suffix('.tmp')
    temporary.write_text(json.dumps(ledger,indent=2),encoding='utf8');temporary.replace(path)
