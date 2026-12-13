"""Explicit, bounded neutral-controls recovery after a training maneuver.

No input backend or OS API is imported or constructed. Only ``step`` accepts an
input owner. Recovery has its own authority and deadline, but remains bound to
the original live capture and honors the same focus/emergency-stop checks.
"""
from copy import deepcopy
from math import isfinite
from threading import get_ident
from typing import Protocol
import time

from .control_feedback import ControlFeedback
from .control_rollout import Controls
from .training_scope import BoundedTrainingScope
from .training_profile import SHORT,FULL
from .world_state import component_rows


class RecoveryInput(Protocol):
    def check(self): ...
    def key_pulse(self, key, duration=.06): ...
    def stop(self): ...
    def release_all(self): ...


def finite(value, name):
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError('finite '+name+' required')
    return float(value)


class StopRecovery:
    """Neutralize telegraph/rudder, then verify two distinct stopped frames.

    ``stop_requested`` is mandatory: the host supplies its Escape/F12/user-stop
    predicate. Never substitute a fresh IO object for an already cancelled one.
    The supplied raw IO must keep its own foreground and emergency checks.

    The stop evidence is historical evidence at the returned source frames. It
    is not a promise that a user or another controller cannot move the ship later.
    """
    SPEED_LIMIT_KNOTS = .05
    RUDDER_LIMIT_RADIANS = .01

    def __init__(self, world, frame, *, authorized, now_game, now_monotonic,
                 stop_requested, remaining_capture_wall_seconds=None,
                 duration_seconds=120., max_key_inputs=12, max_source_age=.75, clock=time.monotonic, pending_command=None, island_training_scenario=None,shore_map=None,confirmed_grounding=False):
        if authorized is not True:
            raise ValueError('explicit stop-recovery authority required')
        if not callable(stop_requested):
            raise ValueError('explicit emergency-stop predicate required')
        if not callable(clock):
            raise ValueError('monotonic clock required')
        if type(max_key_inputs) is not int or not 0 <= max_key_inputs <= 12:
            raise ValueError('recovery key budget must be within 0..12')
        duration = finite(duration_seconds, 'recovery duration')
        if not 0 < duration <= 120:
            raise ValueError('recovery duration must be within 120 seconds')
        mono = finite(now_monotonic, 'monotonic time')
        game = finite(now_game, 'game time')
        sampling = frame.get('probe_sampling') or {}
        limits = sampling.get('capture_limits') or {}
        capture = limits.get('id')
        wall = finite(limits.get('wall_seconds'), 'capture wall limit')
        elapsed = finite(sampling.get('capture_elapsed_wall_seconds'), 'capture elapsed wall time')
        age = max(finite(world.age_seconds, 'world age'), game-finite(world.game_clock, 'source clock'))
        if not 0 <= elapsed < wall:
            raise ValueError('capture has no remaining wall time')
        remaining = wall-elapsed-age
        if remaining_capture_wall_seconds is not None:
            declared = finite(remaining_capture_wall_seconds, 'declared capture remainder')
            if declared <= 0:
                raise ValueError('capture remainder must be positive')
            remaining = min(remaining, declared)
        duration = min(duration, remaining)
        if duration <= 0:
            raise ValueError('capture has no remaining recovery time')
        own = frame.get('own_ship') or {}
        self._scope = BoundedTrainingScope(capture_id=capture, session=frame.get('session'),
            battle_serial=frame.get('battle_serial'), build=str(frame.get('game_version', '')).split(',')[-1].strip(),
            own_parameter_id=(own.get('parameter_binding') or {}).get('parameter_id'), own_entity_id=own.get('uiId'),
            map_name=world.map_name, start_monotonic=mono, duration_seconds=duration,
            allowed_actions=(), max_source_age=max_source_age,profile=FULL if limits.get('purpose')==FULL else SHORT,
            capture_purpose=limits.get('purpose'),island_training_scenario=island_training_scenario,shore_map=shore_map)
        self._scope.observe(world, frame, now_game=game, now_monotonic=mono)
        self._stop_requested = stop_requested
        self._clock = clock
        self._capture_limits = deepcopy(limits)
        self._elapsed_wall = elapsed
        self._scope_deadline = mono+duration
        self._max_source_age=max_source_age
        self._start = mono
        self._max_keys = max_key_inputs
        self._last_input_at = float('-inf')
        self._last_processed_sequence = None
        self._last_signature = None
        self._confirmation_frames = []
        self._confirmed_grounding=confirmed_grounding is True
        self._neutral_drift_frames=[]
        self._io = None
        self._owner = None
        self._feedback = ControlFeedback(timeout=3., replan_missed_input=True)
        self._axis_misses = {}
        self._ack_events = []
        if pending_command is not None:
            axis, expected, sequence, sent = pending_command
            if (axis not in ('telegraph','rudder') or not isinstance(expected, Controls)
                    or sequence > world.sequence or not finite(sent, 'in-flight command time') <= mono):
                raise ValueError('invalid navigation handoff')
            self._feedback.pending_axis = axis
            self._feedback.pending = (expected, sequence, sent)
            self._last_input_at = sent
        self._state, self._failure = 'recovering', None
        self._receipts = []
        self._binding = {'capture_id': capture, 'session': frame['session'], 'battle_serial': frame['battle_serial'],
            'build': str(frame['game_version']).split(',')[-1].strip(), 'own_entity_id': own['uiId'],
            'own_parameter_id': own['parameter_binding']['parameter_id'], 'map_name': world.map_name,
            'start_sequence': frame['sequence'], 'start_game_clock': frame['game_clock']}
        self._controls(world, frame)  # Bind only to a complete observed control state.

    @classmethod
    def from_observation(cls, world, frame, **kwargs):
        return cls(world, frame, **kwargs)

    @staticmethod
    def _controls(world, frame):
        rows = component_rows(frame, 'cruise')
        throttle = [r for r in rows if r.get('type') == 0]
        rudder = [r for r in rows if r.get('type') == 1]
        if len(throttle) != 1 or len(rudder) != 1:
            raise ValueError('unambiguous observed cruise controls required')
        telegraph, command = world.telegraph, world.rudder_command
        speed = finite(world.speed_knots, 'actual ship speed')
        angle = finite(world.rudder_radians, 'actual rudder angle')
        if (type(telegraph) is not int or telegraph not in (-1, 0, 1, 2, 3, 4) or
                type(command) is not int or command not in (-2, -1, 0, 1, 2) or
                (throttle[0].get('state'), throttle[0].get('value')) != (telegraph, speed) or
                (rudder[0].get('state'), rudder[0].get('value')) != (command, angle)):
            raise ValueError('typed/raw observed controls disagree or are invalid')
        return Controls(telegraph, command), speed, angle

    def _validate(self, world, frame, game, mono):
        self._scope.observe(world, frame, now_game=game, now_monotonic=mono)
        sampling = frame.get('probe_sampling') or {}
        if sampling.get('capture_limits') != self._capture_limits:
            raise ValueError('capture limits changed during recovery')
        elapsed = finite(sampling.get('capture_elapsed_wall_seconds'), 'capture elapsed wall time')
        if elapsed < self._elapsed_wall or elapsed >= self._capture_limits['wall_seconds']:
            raise ValueError('capture wall budget expired or regressed')
        self._elapsed_wall = elapsed
        current, speed, angle = self._controls(world, frame)
        signature = (current, speed, angle)
        new_frame = world.sequence != self._last_processed_sequence
        if not new_frame and signature != self._last_signature:
            raise ValueError('control state changed within the same source frame')
        return current, speed, angle, signature, new_frame

    def _check_emergency(self, explicit):
        if type(explicit) is not bool:
            raise ValueError('explicit emergency-stop flag must be boolean')
        requested = self._stop_requested()
        if type(requested) is not bool:
            raise ValueError('emergency-stop predicate must return boolean')
        if explicit or requested:
            raise RuntimeError('recovery emergency stop requested')

    def _fail(self, error, io):
        self._state, self._failure = 'failed', str(error)
        self._confirmation_frames = []
        self._scope.revoke(self._failure)
        for method in ('stop', 'release_all'):
            try:
                getattr(io, method)()
            except Exception as cleanup:
                self._failure += '; '+method+' cleanup: '+str(cleanup)

    def step(self, world, frame, io: RecoveryInput, *, now_game, now_monotonic,
             emergency_stop_requested=False):
        """At most one short input; all other calls only inspect fresh evidence.

        A failed step raises and latches ``state=failed``. It never retries a
        possibly inserted key, clears an IO cancellation, or claims the ship is
        stopped. Call ``status`` to collect its partial receipt and failure.
        """
        if self._state != 'recovering':
            if self._state in ('stopped','grounded_drift'):
                return self.status()
            raise RuntimeError('stop recovery already failed: '+str(self._failure))
        try:
            if hasattr(io, 'gate'):
                raise ValueError('explicit raw input owner required; no strategic wrapper unwrapping')
            thread = get_ident()
            if self._owner is not None and (self._owner != thread or self._io is not io):
                raise ValueError('recovery input owner changed')
            self._owner, self._io = thread, io
            self._check_emergency(emergency_stop_requested)
            io.check()  # Existing foreground/F12/cancel guards remain authoritative.
            anchor_game, anchor_mono = finite(now_game, 'game time'), finite(now_monotonic, 'monotonic time')
            mono = finite(self._clock(), 'current monotonic time')
            if mono < anchor_mono:
                raise ValueError('current monotonic time precedes step anchor')
            game = anchor_game+mono-anchor_mono
            if (self._confirmed_grounding and mono>=self._scope_deadline and len(self._neutral_drift_frames)==2
                    and 0<=mono-self._neutral_drift_frames[-1]['monotonic']<=self._max_source_age
                    and not self._feedback.pending and frame.get('session')==self._binding['session']
                    and frame.get('battle_serial')==self._binding['battle_serial']
                    and frame.get('probe_sampling',{}).get('capture_limits')==self._capture_limits
                    and world.sequence==frame.get('sequence') and 0<=game-world.game_clock<=self._max_source_age):
                controls,speed,angle=self._controls(world,frame)
                if controls==Controls(0,0) and abs(angle)<=self.RUDDER_LIMIT_RADIANS and abs(speed)>=self.SPEED_LIMIT_KNOTS:
                    self._state='grounded_drift';self._failure='neutral grounded ship still drifting at recovery deadline'
                    return self.status()
            current, speed, angle, signature, new_frame = self._validate(world, frame, game, mono)
            pending = self._feedback.pending_command()
            if pending is not None and world.sequence <= pending[2]:
                return self.status()
            self._feedback.acknowledge(current, world.sequence, mono)
            if new_frame and self._confirmed_grounding:
                if (current==Controls(0,0) and abs(angle)<=self.RUDDER_LIMIT_RADIANS
                        and abs(speed)>=self.SPEED_LIMIT_KNOTS and not self._feedback.pending):
                    self._neutral_drift_frames=(self._neutral_drift_frames+[dict(sequence=world.sequence,
                        monotonic=mono,speed_knots=speed,rudder_radians=angle)])[-2:]
                else:self._neutral_drift_frames.clear()
            if pending is not None and self._feedback.pending is None:
                axis, expected, source, sent = pending
                missed = self._feedback.missed_frame == world.sequence
                self._ack_events.append(dict(axis=axis, source_sequence=source, observed_sequence=world.sequence,
                    expected=getattr(expected, axis), actual=getattr(current, axis), acknowledged=not missed))
                self._axis_misses[axis] = self._axis_misses.get(axis, 0) + 1 if missed else 0
                if self._axis_misses[axis] >= 2:
                    raise RuntimeError('stop recovery axis unresponsive twice: '+axis)
            for axis in getattr(world,'jammed_axes',()):
                if getattr(current,axis) != 0:
                    raise RuntimeError('stop recovery axis jammed: '+axis)
            stopped = (current == Controls(0, 0) and abs(speed) < self.SPEED_LIMIT_KNOTS and
                       abs(angle) <= self.RUDDER_LIMIT_RADIANS and self._feedback.pending is None)
            if not stopped:
                self._confirmation_frames = []
            elif new_frame:
                self._confirmation_frames.append({'source_sequence': world.sequence, 'game_clock': world.game_clock,
                    'observed_at_monotonic': mono, 'speed_knots': speed, 'rudder_radians': angle,
                    'telegraph': current.telegraph, 'rudder_command': current.rudder})
            self._last_processed_sequence, self._last_signature = world.sequence, signature
            if len(self._confirmation_frames) >= 2:
                self._state = 'stopped'
                return self.status()
            if mono-self._last_input_at < 1.:
                return self.status()
            key = self._feedback.preview_key(current, Controls(0, 0), world.sequence, mono)
            if key is None:
                return self.status()
            if len(self._receipts) >= self._max_keys:
                raise RuntimeError('stop-recovery key budget exhausted')
            if mono+.06 >= self._scope_deadline:
                raise RuntimeError('recovery deadline too close for a complete key pulse')
            self._check_emergency(emergency_stop_requested)
            io.check()
            mono = finite(self._clock(), 'pre-input monotonic time')
            game = anchor_game+mono-anchor_mono
            self._scope.observe(world, frame, now_game=game, now_monotonic=mono)
            if mono-self._last_input_at < 1.:
                return self.status()
            if mono+.06 >= self._scope_deadline:
                raise RuntimeError('recovery deadline too close for a complete key pulse')
            receipt = {'number': len(self._receipts)+1, 'key': key, 'source_sequence': world.sequence,
                'game_clock': world.game_clock, 'reserved_at_monotonic': mono,
                'before': {'telegraph': current.telegraph, 'rudder': current.rudder},
                'desired': {'telegraph': 0, 'rudder': 0}, 'input_inserted': False,
                'outcome_unverified': True, 'stopped_observed': False}
            self._receipts.append(receipt)
            self._last_input_at = mono
            io.key_pulse(key, .06)
            receipt.update(input_inserted=True, outcome_unverified=False)
            self._check_emergency(emergency_stop_requested)
            io.check()
            if self._clock() > self._scope_deadline:
                raise RuntimeError('recovery deadline elapsed during input')
            self._feedback.submitted(key, current, Controls(0, 0), world.sequence, mono)
            return self.status()
        except Exception as error:
            self._fail(error, self._io or io)
            raise

    def status(self):
        return {'state': self._state, 'stopped_observed': self._state == 'stopped',
            'failure': self._failure, 'binding': deepcopy(self._binding),
            'start_monotonic': self._start, 'deadline_monotonic': self._scope_deadline,
            'maximum_key_inputs': self._max_keys, 'reserved_key_inputs': len(self._receipts),
            'input_receipts': deepcopy(self._receipts),
            'awaiting_control_ack': self._feedback.pending is not None, 'ack_events': list(self._ack_events),
            'stopped_evidence': deepcopy(self._confirmation_frames),'neutral_drift_evidence':deepcopy(self._neutral_drift_frames),
            'thresholds': {'speed_strictly_below_knots': self.SPEED_LIMIT_KNOTS,
                           'absolute_rudder_at_most_radians': self.RUDDER_LIMIT_RADIANS,
                           'distinct_stopped_frames': 2},
            'authority': 'separate bounded neutral-controls recovery; original capture and emergency gates retained',
            'weapon_release_authorized': False}
