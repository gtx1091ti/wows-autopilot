"""Read-only interpretation of the PortObserver snapshot. Never authorizes input."""
from math import isfinite


def _number(value):
    return type(value) in (int, float) and isfinite(value)


def _one(fields, name, *, selected=False):
    entry = fields.get(name)
    if not isinstance(entry, dict) or entry.get('state') != 'observed':
        return {}
    count = entry.get('count')
    if type(count) is not int or count < 1 or (not selected and count != 1):
        return {}
    rows = entry.get('rows')
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        return {}
    return rows[0]


def inspect_port(snapshot, *, session, now, build):
    """Classify one heartbeat. Older change timestamps are normal in a static port."""
    info = {'phase': 'unknown', 'inputs_allowed': False}
    def outcome(phase, reason):
        return dict(info, phase=phase, reason=reason)

    if build != '13699633' or not isinstance(snapshot, dict) or snapshot.get('schema') != 1:
        return outcome('unknown', 'unsupported_source')
    if not _number(session) or snapshot.get('session') != session or snapshot.get('read_only') is not True:
        return outcome('unknown', 'session_mismatch')
    at, seq = snapshot.get('at'), snapshot.get('seq')
    if (not _number(now) or not _number(at) or at < session or not 0 <= now-at <= 1.5
            or type(seq) is not int or seq < 1):
        return outcome('unknown', 'invalid_heartbeat')
    info.update(seq=seq, age=now-at)
    if snapshot.get('in_battle') is True:
        return outcome('battle', 'battle_shown')
    changes = snapshot.get('changes')
    if (snapshot.get('in_battle') is not False or not isinstance(changes, list)
            or not 1 <= len(changes) <= 8 or not isinstance(changes[-1], dict)):
        return outcome('unknown', 'missing_change')
    last = changes[-1]
    fields = last.get('fields')
    if (not isinstance(fields, dict) or not _number(last.get('at')) or not session <= last['at'] <= at
            or type(last.get('seq')) is not int or not 1 <= last['seq'] <= seq):
        return outcome('unknown', 'invalid_change')
    login = _one(fields, 'loginProgress')
    if login.get('isConnected') is False:
        return outcome('offline', 'not_connected')
    if login.get('isConnected') is not True or login.get('doneLoading') is not True:
        return outcome('loading' if login.get('doneLoading') is False else 'unknown', 'login_not_ready')
    windows = _one(fields, 'windowManager').get('windows')
    top = windows.get('top') if isinstance(windows, dict) else None
    ship = _one(fields, 'shipSelection')
    mode = _one(fields, 'battleType', selected=True)
    denials = mode.get('denials')
    reasons = denials.get('count') if isinstance(denials, dict) else None
    info.update(ship_id=ship.get('currentShipId'), mode_id=mode.get('battleTypeGameParamId'),
                top=top, denial_count=reasons, change_seq=last['seq'])
    if 'active_ship' in fields:
        info['active_ship']=fields['active_ship']
        if type(info['active_ship']) is not int or info['active_ship'] != info['ship_id']:
            return outcome('review', 'selection_sources_disagree')
    if top == 'EmptyWindowWithHideBelow':
        return outcome('transition', 'loading_overlay')
    for name, key in [('gamefaceGlobalState','gamefaceHasControl'),('webBrowserGlobalState','browserHasControl')]:
        if _one(fields, name).get(key) is True:
            return outcome('overlay', name)
    for name in ('surveyData', 'battleResultsStructured'):
        entry = fields.get(name)
        if not isinstance(entry, dict) or entry.get('state') != 'empty' or entry.get('count') != 0:
            return outcome('review', name)
    if not ship or not mode or mode.get('selected') is not True:
        return outcome('unknown', 'no_unique_selection')
    if type(info['ship_id']) is not int or type(info['mode_id']) is not int:
        return outcome('unknown', 'ids_unreadable')
    if info['ship_id'] != 4074714928 or info['mode_id'] != 4266503088 or mode.get('type') != 'EventBattle':
        return outcome('other_selection', 'unmatched_observed_pair')
    if type(reasons) is not int or reasons < 0 or type(mode.get('status')) is not int:
        return outcome('unknown', 'availability_unreadable')
    if ship.get('isFitForBattleType') is not True or reasons or mode['status'] != 0:
        return outcome('review', 'availability_differs')
    if (_one(fields,'gamefaceGlobalState').get('gamefaceHasControl') is not False
            or not isinstance(fields.get('webBrowserGlobalState'),dict)
            or (fields['webBrowserGlobalState'].get('state') != 'empty'
                and _one(fields,'webBrowserGlobalState').get('browserHasControl') is not False)):
        return outcome('review', 'unconfirmed_window')
    if top == 'ModalWindowAlmanacs':
        return outcome('daily_rewards', 'rewards_cover_port')
    if top != 'ChatNotificationsPanel':
        return outcome('review', 'unconfirmed_window')
    return outcome('port_candidate', 'matches_observed_port_requires_independent_confirmation')


class PortReturnReceipt:
    """Observe a single daily-rewards dismissal, never request or repeat a key.

    Bind to the last pre-action snapshot and require a fresh post-action
    change, then a second distinct heartbeat for the same port state.
    """
    def __init__(self, snapshot, *, session, issued_at, build):
        before=inspect_port(snapshot, session=session, now=issued_at, build=build)
        if before['phase']!='daily_rewards' or 'active_ship' not in before:
            raise ValueError('confirmed daily rewards and two matching ship sources required')
        self.session=session
        self.build=build
        self.issued_at=issued_at
        self.before=before
        self.last_seq=before['seq']
        self.last_at=snapshot['at']
        self.first=None
        self.result=None

    def observe(self, snapshot, *, now):
        if self.result is not None:
            return self.result
        if not _number(now) or now<self.issued_at or now-self.issued_at>10:
            self.result='expired'
            return self.result
        row=inspect_port(snapshot,session=self.session,now=now,build=self.build)
        if row['phase']=='unknown':
            if row['reason']=='session_mismatch':
                self.result='session_changed'
            self.first=None
            return self.result or 'pending'
        if row['seq']<=self.last_seq or snapshot['at']<=self.last_at:
            return 'pending'
        self.last_seq=row['seq']
        self.last_at=snapshot['at']
        if row['phase'] in ('offline','battle','other_selection') or row['reason']=='selection_sources_disagree':
            self.result='context_changed'
            return self.result
        if (row['phase']!='port_candidate' or 'active_ship' not in row
                or row['change_seq']<=self.before['seq']
                or snapshot['changes'][-1]['at']<self.issued_at):
            self.first=None
            return 'pending'
        if self.first==row['change_seq']:
            self.result='port_observed'
            return self.result
        self.first=row['change_seq']
        return 'pending'
