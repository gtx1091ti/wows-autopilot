"""Receipts for a single cross-battle transition. No UI actions or input."""
import json
import math

from .port_observation import inspect_continuation, next_battle_observed

PREFIX = 'port-continuation '


def request_record(snapshot, issued_at):
    """A durable intent precedes the click so a later helper failure cannot trigger a retry."""
    before = None
    if isinstance(snapshot, dict):
        before = {key: snapshot.get(key) for key in
                  ('schema','session','at','seq','battle_serial','in_battle','read_only')}
        before['changes'] = (snapshot.get('changes') or [])[-1:]
    return PREFIX + json.dumps(dict(issued_at=issued_at, before=before),separators=(',',':'))


class Continuation:
    def __init__(self, key, issued_at, before, deadline):
        self.key = key
        self.issued_at = issued_at
        self.before = before
        self.deadline = deadline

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
                if not isinstance(before,dict) or before.get('battle_serial')!=key[1]:
                    before=None
                return cls(key,stamp,before,deadline)
            except (ValueError,KeyError,TypeError):
                continue
        return None

    def poll(self, state, flow, *, now, monotonic):
        if state.get('session') != self.key[0]:
            return 'session_changed'
        serial=state.get('battle_seq')
        if type(serial) is not int or serial not in (self.key[1], self.key[1]+1):
            return 'serial_changed'
        at=state.get('at')
        if (state.get('in_battle') is True and serial==self.key[1]+1 and
                type(at) in (int,float) and self.issued_at < at <= now and now-at<=10):
            # AutoTask increments this counter only on onBattleShown. If an
            # observer also attested the origin, require both sources.
            if not self.before or flow is None:
                return 'shown_by_task'
            current=flow.read(terminal=True)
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
                elif after.get('in_battle') is True and after.get('battle_serial')==serial:
                    return 'shown_without_terminal_proof'
        if monotonic>=self.deadline:
            return 'unconfirmed'
        return 'waiting'
