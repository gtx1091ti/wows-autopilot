"""Nonblocking weapon-slot handoff using fresh game HUD receipts."""
from math import isfinite

from .weapon_ui import observed_weapon_mode
from .fleet_weapons import own_id, shell_type, observed_torpedo_battery


class TorpedoSlotExchange:
    def __init__(self):
        self.phase = 'idle'
        self.context = None
        self.target = None
        self.shell = None
        self.last_sequence = None
        self.deadline = None
        self.cancelled = False
        self.last_requested_mode = None

    def original_view_confirmed(self, frame):
        """Read-only check for handing the view back after a missing receipt."""
        own = frame.get('own_ship') or {}
        identity = (frame.get('session'), frame.get('battle_serial'), own.get('uiId'))
        ammo = (own.get('fire_control') or {}).get('selected_ammo_ids') or {}
        return (self.context == identity and self.shell is not None
                and own.get('alive') == 1 and bool(frame.get('battle_started'))
                and observed_weapon_mode(frame) == 0 and ammo.get('main') == self.shell)

    def advance(self, frame, now, target, send_key):
        """One game-frame step. Caller owns camera arbitration and the scoped key backend.

        A missing proposal should be represented as no target only when the caller
        has positively invalidated the prior choice. A pending ack never resends a key.
        """
        identity = (frame.get('session'), frame.get('battle_serial'),
                    (frame.get('own_ship') or {}).get('uiId'))
        if self.phase == 'idle' and target is None:
            return self.phase
        if self.phase in ('completed','context_changed','operator_stop'):
            return self.phase
        if self.context is not None and identity != self.context:
            self.phase = 'context_changed'
            return self.phase
        if not isfinite(now) or not 0 <= now-frame['game_clock'] <= .75:
            return self.phase
        seq = frame['sequence']
        if self.last_sequence is not None and seq <= self.last_sequence:
            return self.phase
        self.last_sequence = seq
        if self.phase != 'idle' and target != self.target:
            self.cancelled = True
        mode = observed_weapon_mode(frame)
        own = frame.get('own_ship') or {}
        shell = ((own.get('fire_control') or {}).get('selected_ammo_ids') or {}).get('main')
        if own.get('alive') != 1 or not frame.get('battle_started'):
            self.phase = 'context_changed'
            return self.phase
        if self.phase == 'idle':
            kind=shell_type(own_id(frame),shell)
            if mode!=0 or not kind or not observed_torpedo_battery(frame):
                return self.phase
            self.context, self.target, self.shell = identity, target, shell
            self.return_key='2' if kind=='AP' else '1'
            self.phase, self.deadline = 'waiting_torpedo', now+2
            self.last_requested_mode = 2
            send_key('3')
        elif self.last_requested_mode == 0:
            if self.original_view_confirmed(frame):
                self.phase = 'completed'
            elif now >= self.deadline:
                self.phase = 'unconfirmed'
        else:
            # A delayed mode change after the entry deadline is evidence to
            # restore the original slot only, even if the old target reappeared.
            if self.phase == 'waiting_torpedo' and now >= self.deadline:
                self.cancelled = True
                self.phase = 'unconfirmed'
            if mode == 2 and self.cancelled:
                self.phase, self.deadline = 'waiting_main', now+2
                self.last_requested_mode = 0
                send_key(self.return_key)
            elif mode == 2:
                self.phase = 'torpedo_selected'
            elif self.phase == 'torpedo_selected':
                self.cancelled = True
                self.phase = 'completed' if self.original_view_confirmed(frame) else 'unconfirmed'
        return self.phase

    def stop(self):
        self.phase = 'operator_stop'
