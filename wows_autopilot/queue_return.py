"""Observe a return to the same dock after matchmaking. No UI input."""
from math import isfinite

from .port_button import solo_dock
from .port_observation import disconnect_since, inspect_port


class QueueReturned(Exception):
    """A reserved request reached matchmaking and then a stable, idle dock."""


def queue_origin(snapshot, issued_at):
    return dict(session=snapshot.get('session'), serial=snapshot.get('battle_serial'),
                seq=snapshot.get('seq'), issued_at=issued_at)


class QueueReturn:
    """Do not infer cancellation from a missing route, timeout, or loading window."""

    def __init__(self, origin):
        self.origin=origin
        self.last_seq=origin['seq']
        self.last_at=origin['issued_at']
        self.match_seq=None
        self.dock=None
        self.finished=False

    @classmethod
    def create(cls, origin):
        if (not isinstance(origin,dict) or type(origin.get('seq')) is not int or origin['seq']<1
                or type(origin.get('serial')) is not int or origin['serial']<0
                or any(type(origin.get(k)) not in (int,float) or not isfinite(origin[k])
                       for k in ('session','issued_at')) or origin['session']>origin['issued_at']):
            return None
        return cls(origin)

    def observe(self, sample, *, now, build):
        if self.finished:return None
        if not isinstance(sample,dict):
            self.dock=None
            return None
        if (sample.get('session')!=self.origin['session'] or sample.get('battle_serial')!=self.origin['serial']
                or sample.get('in_battle') is not False):
            self.finished=True
            return None
        row=inspect_port(sample,session=self.origin['session'],now=now,build=build,duty_mode=self.origin.get('duty_mode',1))
        if row['phase']=='unknown':
            self.dock=None
            return None
        if sample['seq']<=self.last_seq or sample['at']<=self.last_at:return None
        self.last_seq,self.last_at=sample['seq'],sample['at']
        change=sample['changes'][-1]
        # A reconnect can land on the idle dock too. Do not turn this into
        # proof of cancellation. A subsequent actual battle can still bind.
        if (disconnect_since(sample,self.origin['seq']) or row['reason']=='battle_loading'
                or change['fields'].get('preparing_for_battle') is True):
            self.finished=True
            return None
        if (row['reason']=='matchmaking_route' and change['seq']>self.origin['seq']
                and change['at']>=self.origin['issued_at']):
            self.match_seq=sample['seq']
            self.dock=None
            return None
        if (not self.match_seq or row['phase']!='port_candidate' or 'active_ship' not in row
                or change['seq']<=self.match_seq or not solo_dock(sample)):
            self.dock=None
            return None
        if self.dock is None or self.dock[0]!=change['seq']:
            self.dock=(change['seq'],sample['at'],1)
            return None
        self.dock=(self.dock[0],self.dock[1],self.dock[2]+1)
        if self.dock[2]<3 or sample['at']-self.dock[1]<1.:return None
        self.finished=True
        return dict(match_seq=self.match_seq, dock_seq=change['seq'], confirmed_seq=self.last_seq)
