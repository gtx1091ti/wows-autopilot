"""Receipts for a single cross-battle transition. No UI actions or input."""
import json
import math

from .port_observation import inspect_continuation, inspect_port, next_battle_observed
from .queue_return import QueueReturn, queue_origin

PREFIX = 'port-continuation '

UNPOSTED_STATES=frozenset(('unverified','no_unique_button','label_changed','geometry_changed',
                           'view_changed','stale','cursor_not_pressed'))


def unposted_continuation(text, code, key):
    """Only a completed pre-down review permits the zero-queue return worker.

    Absence of a request line is not evidence. Even a torn reservation
    takes precedence over a later negative report.
    """
    if (code!=2 or not key or type(key[1]) is not int or key[1]<1
            or any(line.startswith(PREFIX) for line in text.splitlines())):
        return None
    try:
        record=json.loads(text.rstrip().splitlines()[-1])
    except (ValueError,IndexError):
        return None
    if (isinstance(record,dict) and record.get('unposted') is True
            and type(record.get('battle_serial')) is int and record['battle_serial']==key[1]
            and record.get('next_battle') is False and record.get('clicked') is None
            and not record.get('cursor_verified_input_inserted')
            and isinstance(record.get('state'),str) and record['state'] in UNPOSTED_STATES):
        return record['state']
    return None


def request_record(snapshot, issued_at):
    """A durable intent precedes the click so a later helper failure cannot trigger a retry."""
    before = None
    if isinstance(snapshot, dict):
        before = {key: snapshot.get(key) for key in
                  ('schema','session','at','seq','battle_serial','in_battle','read_only')}
        before['changes'] = (snapshot.get('changes') or [])[-1:]
        # A results screen follows quit. Without that event the reader
        # cannot tell a visible result from an old result left in memory.
        before['transitions'] = (snapshot.get('transitions') or [])[-1:]
    return PREFIX + json.dumps(dict(issued_at=issued_at, before=before),separators=(',',':'))


def review_results(current, *, serial, now, build, returning=False):
    """Check whether the current results view merits visual confirmation.

    Never use the results entity alone, or infer the visibility of a control.
    """
    if not current:
        return False
    snapshot, view = current
    if (type(serial) is not int or serial<=0 or snapshot.get('battle_serial')!=serial
            or snapshot.get('in_battle') is not False or view.get('phase')!='results'
            or (not returning and (type(view.get('warning_mask')) is not int or view['warning_mask']!=0))):
        return False
    row=inspect_port(snapshot,session=snapshot.get('session'),now=now,build=build,duty_mode=None)
    return row['phase']=='results' and row.get('selection_ready') is True


def review_terminal(current, *, serial, now, build, returning=False):
    """Screen-side retry button review, not authorization from the mere fact of a sinking."""
    if not current:
        return False
    snapshot, view=current
    if view.get('phase')=='results':
        return review_results(current,serial=serial,now=now,build=build,returning=returning)
    return _review_exit(current,serial,now,build,False,returning)


def review_open_exit(current, *, serial, now, build, returning=False):
    """Allow opening the observed spectator menu, never a click or a queue."""
    return bool(current) and _review_exit(current,serial,now,build,True,returning)


def _review_exit(current,serial,now,build,opening,returning):
    snapshot,view=current
    if (type(serial) is not int or serial<1 or snapshot.get('battle_serial')!=serial or
            snapshot.get('in_battle') is not True):
        return False
    row=inspect_continuation(snapshot,session=snapshot.get('session'),now=now,build=build)
    allowed=('sunk',) if opening else ('sunk','battle_ended')
    expected='Battle' if opening else 'ConfirmExitBattleModalWindow'
    if (row['phase'] not in allowed or (not returning and row.get('warning_mask')!=0) or row.get('top')!=expected
            or view.get('phase')!=row['phase'] or view.get('top')!=expected):
        return False
    fields=snapshot['changes'][-1]['fields']
    survey=fields.get('surveyData')
    if (returning and row.get('retained_while_sunk') and view.get('retained_while_sunk')):
        # This permits the independently verified return action only.
        # The automatic requeue path still requires a clear survey state.
        pass
    elif not isinstance(survey,dict) or survey.get('state')!='empty' or survey.get('count')!=0:
        return False
    for name,key in (('gamefaceGlobalState','gamefaceHasControl'),('webBrowserGlobalState','browserHasControl')):
        component=fields.get(name)
        if not isinstance(component,dict):
            return False
        if component.get('state')=='empty' and component.get('count')==0:
            continue
        rows=component.get('rows')
        if (component.get('state')!='observed' or component.get('count')!=1 or
                not isinstance(rows,list) or len(rows)!=1 or not isinstance(rows[0],dict)
                or rows[0].get(key) is not False):
            return False
    return True


class Continuation:
    def __init__(self, key, issued_at, before, deadline):
        self.key = key
        self.issued_at = issued_at
        self.before = before
        self.deadline = deadline
        self.queue_return=QueueReturn.create(dict(queue_origin(before,issued_at),duty_mode=None)) if isinstance(before,dict) else None

    @classmethod
    def from_log(cls, text, key, deadline):
        if not key or len(key)!=2 or type(key[1]) is not int or key[1]<1:
            return None
        for line in text.splitlines():
            if not line.startswith(PREFIX):
                continue
            try:
                record=json.loads(line[len(PREFIX):])
                stamp=record['issued_at']
                if type(stamp) not in (int,float) or not math.isfinite(stamp):
                    continue
                before=record.get('before')
                if before is not None and (not isinstance(before,dict) or before.get('battle_serial')!=key[1]):
                    return cls(key,stamp,{'invalid_origin':True},deadline)
                return cls(key,stamp,before,deadline)
            except (ValueError,KeyError,TypeError):
                continue
        return None

    def poll(self, state, flow, *, now, monotonic):
        if self.before and self.before.get('invalid_origin'):
            return 'origin_unconfirmed'
        if state.get('session') != self.key[0]:
            return 'session_changed'
        serial=state.get('battle_seq')
        if type(serial) is not int or serial not in (self.key[1], self.key[1]+1):
            return 'serial_changed'
        at=state.get('at')
        if (self.queue_return and flow is not None and serial==self.key[1] and state.get('in_battle') is False
                and type(at) in (int,float) and self.issued_at < at <= now and now-at<=10):
            current=flow.read(terminal=True)
            if self.queue_return.observe(current[0] if current else None,now=now,build=flow.build):
                return 'returned_to_port'
        if (state.get('in_battle') is True and serial==self.key[1]+1 and
                type(at) in (int,float) and self.issued_at < at <= now and now-at<=10):
            # AutoTask increments this counter only on onBattleShown. If an
            # observer also attested the origin, require both sources.
            if not self.before:
                return 'shown_by_task'
            current=flow.read(terminal=True) if flow is not None else None
            if current:
                after,_=current
                if after['session']!=self.before.get('session'):
                    return 'session_changed'
                prior=inspect_continuation(self.before,session=after['session'],
                                           now=self.issued_at,build=flow.build)
                if prior['phase'] in ('sunk','battle_ended','results'):
                    if next_battle_observed(self.before,after,requested_at=self.issued_at,
                                            now=now,build=flow.build):
                        return 'shown_by_both'
                else:
                    return 'origin_unconfirmed'
        if monotonic>=self.deadline:
            return 'unconfirmed'
        return 'waiting'
