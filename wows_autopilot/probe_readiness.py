"""Read-only checks for automatic queue and takeover."""
from datetime import datetime
import json
import time


def require_rearm(status, digest, *, task_session=None):
    # Staging new fields cannot register a callback in a paused client.
    if (not isinstance(status,dict) or status.get('state')!='paused' or
            type(status.get('event_rearm_protocol')) is not int or status['event_rearm_protocol']!=1):
        raise ValueError('客户端未注册战斗唤醒回调，已停止自动排队。请检查探针安装并重启游戏。')
    session=status.get('session')
    if (not isinstance(session,str) or not session or not digest or
            status.get('loaded_source_sha256')!=digest or
            status.get('sampling_active',status.get('sampling_callback_registered')) is not False):
        raise ValueError('客户端未确认加载并暂停当前探针，已停止自动排队。')
    if task_session is not None:
        try:
            gap=abs((datetime.fromisoformat(session)-datetime.fromisoformat(task_session)).total_seconds())
        except (TypeError,ValueError,OverflowError):
            raise ValueError('invalid probe or client session') from None
        if gap>5:
            raise ValueError('探针回执与当前客户端会话不一致，已停止自动排队。')


def check_live_rearm(source,digest,*,capture=None,fields=None):
    status=json.loads((source/'paused-status.json').read_bytes())
    task_path=source.parent/'AutoTask'/'auto-task.json'
    for attempt in range(3):
        try:
            task=json.loads(task_path.read_bytes())
            break
        except (ValueError,OSError):
            if attempt==2:raise
            time.sleep(.004)
    if not isinstance(task,dict) or not task.get('session'):
        raise ValueError('missing client session for automatic queue')
    require_rearm(status,digest,task_session=task['session'])
    if capture is not None:
        previous=(status.get('capture_limits') or {}).get('id')
        expected=dict(previous_session=status['session'],previous_capture_id=previous,capture_id=capture)
        if (not isinstance(fields,dict) or fields.get('enable_event_rearm') is not True
                or fields.get('revision')!=capture or previous==capture
                or fields.get('arm_next_battle')!=expected):
            raise ValueError('staged battle no longer matches the loaded probe session')
    return status
