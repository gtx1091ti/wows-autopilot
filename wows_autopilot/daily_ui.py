"""Structured daily XP facts with account/period provenance; no queue inputs."""
import hashlib
from datetime import datetime,timezone
from math import isfinite
from .daily_cycle import CaptureStamp,CycleIntent


def integer(value):
    if type(value) is int:return value
    if type(value) is float and isfinite(value) and abs(value)<=2**53 and value.is_integer():return int(value)
    return None


def decode_daily_progress(frame,schema):
    result={'usable':False,'missing':[],'input_sent':False,'live_binding_verified':False}
    if str(frame.get('game_version','')).split(',')[-1]!=schema['build']:
        result['missing'].append('schema_build_mismatch');return result
    raw=frame.get('port_progress') or {};account=raw.get('account') or {};storage=raw.get('storage') or {};config=raw.get('config') or {}
    account_id=integer(account.get('dbId'));realm=account.get('realm');xp=integer(storage.get('lootExp'))
    prices=config.get('prices');prices=[integer(v) for v in prices] if isinstance(prices,(list,tuple)) else None
    max_boxes=integer(config.get('maxBought'));bought=integer(storage.get('boughtToday'));inventory=integer(storage.get('inStorage'))
    boundary=storage.get('dropAt');source_entity=raw.get('lootbox_ui_entity_id')
    if (account_id is None or account_id<=0 or account.get('isSelfPlayer') is not True or
        not isinstance(realm,str) or not realm):result['missing'].append('own_account_scope')
    if frame.get('battle_started') not in (False,0) or account.get('inBattle') is not False or account.get('online') is not True:
        result['missing'].append('online_outside_battle_context')
    if type(source_entity) is not int:result['missing'].append('same_entity_lootbox_binding')
    if xp is None or xp<0:result['missing'].append('daily_cumulative_xp')
    if (prices is None or len(prices)!=3 or any(v is None for v in prices) or
        not 0<prices[0]<prices[1]<prices[2] or max_boxes!=3):result['missing'].append('three_ordered_thresholds')
    if bought is None or not 0<=bought<=3 or inventory is None or inventory<0:result['missing'].append('container_counters')
    if (not result['missing'] and bought and xp<prices[bought-1]):result['missing'].append('claim_count_contradicts_cumulative_xp')
    if type(boundary) not in (int,float) or not isfinite(boundary) or boundary<=0:result['missing'].append('reset_boundary_token')
    if not isinstance(frame.get('session'),str) or not frame['session'] or type(frame.get('sequence')) is not int:result['missing'].append('capture_identity')
    try:
        instant=datetime.fromisoformat(frame['utc'])
        captured=(instant.replace(tzinfo=timezone.utc) if instant.tzinfo is None else instant.astimezone(timezone.utc)).timestamp()
    except (ValueError,TypeError,KeyError):result['missing'].append('capture_timestamp');captured=None
    if result['missing']:return result
    scope=hashlib.sha256((realm+':'+str(account_id)).encode()).hexdigest()[:24]
    token=float(boundary).hex()
    remaining=next((t-xp for t in prices if xp<t),0)
    progress={'progress_source':'structured_lootbox_ui','daily_xp':xp,'daily_thresholds':prices,'daily_goal':prices[-1],
              'next_box_remaining':remaining,'daily_period_token':token}
    result.update(usable=True,progress=progress,capture_stamp=CaptureStamp(frame['session'],str(frame['sequence']),captured,scope),
                  source_ui_entity_id=source_entity,bought_today=bought,in_storage=inventory,
                  third_box_xp_reached=xp>=prices[-1],remaining_to_third_box=max(0,prices[-1]-xp),
                  limitations=['port/queue scene and selected ship/mode must be supplied by a separately verified same-frame observer',
                               'dropAt is an opaque boundary token, not a verified UTC reset time',
                               'live component accessibility and update ordering still require validation'])
    return result


def join_port_scene(observation,scene,scene_frame_id):
    """Join same-frame port context; never invent ship/mode from XP data."""
    if not observation['usable']:raise ValueError('daily observation incomplete')
    if str(scene_frame_id)!=observation['capture_stamp'].frame_id:raise ValueError('scene/daily frame mismatch')
    if scene.get('phase')!='port':raise ValueError('confirmed port scene required')
    return dict(scene,**observation['progress'])


def decide_port_progress(cycle,observation,scene,scene_frame_id,now,combat_ready=False):
    """An incomplete structured read invalidates old progress before any retry."""
    if not observation['usable']:
        cycle.invalidate_progress()
        return CycleIntent('observe_again','structured daily observation incomplete')
    try:parsed=join_port_scene(observation,scene,scene_frame_id)
    except ValueError:
        cycle.invalidate_progress()
        return CycleIntent('hold','port scene and daily observation are not bound to the same frame')
    return cycle.decide(parsed,observation['capture_stamp'],now,combat_ready= combat_ready)
