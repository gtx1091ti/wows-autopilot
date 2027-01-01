"""Strict own-secondary observation and bounded disable-only confirmation.

No client, filesystem, or OS API is used here. The host supplies observations,
the original raw input owner, a monotonic clock, and its emergency predicate.
The component binding/polarity remains a live-validation requirement.
"""
from .client_data import profile as client_profile
from copy import deepcopy
from math import isfinite
import time

from .training_scope import BoundedTrainingScope
from .ship_identity import SCHLIEFFEN
from .training_profile import SHORT,FULL
from .world_state import component_rows


def finite(value, name):
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError('finite '+name+' required')
    return float(value)


def decode_secondary_state(frame):
    """Unknown/ambiguous values never become an assumed on/off state."""
    result = {'state': 'secondary_state_unavailable', 'enabled': None, 'raw_enabled': None, 'reasons': [],
        'source_sequence': frame.get('sequence'), 'observed_game_clock': frame.get('game_clock'),
        'input_sent': False, 'component_binding_live_verified': False,
        'enabled_polarity_live_verified': False}
    own = frame.get('own_ship') or {}
    identity = own.get('uiId')
    globals_ = (frame.get('components') or {}).get('global') or {}
    rows = globals_.get('shipATBA')
    self_rows = globals_.get('selfVehicle')
    camera = component_rows(frame, 'camera')
    vehicle = (own.get('status') or {}).get('vehicle_id')
    if (frame.get('schema') != 2 or type(identity) is not int or identity <= 0 or
            type(vehicle) is not int or vehicle <= 0 or type(own.get('alive')) not in (bool, int) or own.get('alive') != 1):
        result['reasons'].append('living_own_ship_identity_unavailable')
        return result
    if (not isinstance(self_rows, list) or len(self_rows) != 1 or
            not isinstance(self_rows[0], dict) or self_rows[0].get('entity_id') != identity or
            type(self_rows[0].get('entity_id')) is not int or
            len(camera) != 1 or camera[0].get('observedShipId') != vehicle or camera[0].get('observing') is not False):
        result['reasons'].append('own_observed_ui_binding_unavailable')
        return result
    if (not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict) or
            type(rows[0].get('entity_id')) is not int or rows[0]['entity_id'] != identity or
            not isinstance(rows[0].get('data'), dict)):
        result['reasons'].append('unique_own_shipATBA_binding_unavailable')
        return result
    value = rows[0]['data'].get('enabled')
    result['raw_enabled'] = deepcopy(value)
    # The native wrapper represents this documented Boolean as int0/int1 on
    # build13699633. OFF->ON->OFF was witnessed with the same own UI entity.
    # Do not use bool(value): floats, strings, unknown objects and other ints
    # must not become an actionable toggle state.
    if not (type(value) is bool or type(value) is int and value in (0, 1)):
        result['reasons'].append('shipATBA_enabled_not_boolean_or_int01')
        return result
    result.update(state='decoded_secondary_state', enabled=bool(value), own_ui_id=identity,
        binding_source='unique shipATBA entity equals own uiId; selfVehicle and observed-own camera agree')
    if (str(frame.get('game_version', '')).split(',')[-1].strip() == client_profile.build() and
            (own.get('parameter_binding') or {}).get('parameter_id') == SCHLIEFFEN):
        result.update(component_binding_live_verified=True, enabled_polarity_live_verified=True,
            validation_evidence='director-training-20261205T121409Z: secondary-off-before/on-observed/off-after')
    return result


class SecondaryShutdown:
    """Try P at most once, then require two distinct new False observations.

    A single observed False needs no input. No missing/unknown value is toggled.
    A failed or uncertain input consumes its attempt permanently. Failure here
    never clears/stops/reconstructs the supplied raw IO, allowing a separately
    authorized neutral-controls recovery to inspect its actual cancellation.
    """
    def __init__(self, world, frame, *, authorized, now_game, now_monotonic,
                 stop_requested, remaining_capture_wall_seconds=None,
                 duration_seconds=10., max_source_age=.75, clock=time.monotonic):
        if authorized is not True:
            raise ValueError('explicit secondary-disable authority required')
        if not callable(stop_requested) or not callable(clock):
            raise ValueError('emergency predicate and monotonic clock required')
        duration = finite(duration_seconds, 'secondary shutdown duration')
        age_limit = finite(max_source_age, 'source age limit')
        if not 0 < duration <= 10 or not 0 < age_limit <= .75:
            raise ValueError('secondary shutdown is limited to10s and0.75s source age')
        mono, game = finite(now_monotonic, 'monotonic time'), finite(now_game, 'game time')
        sampling = frame.get('probe_sampling') or {}
        limits = sampling.get('capture_limits') or {}
        wall = finite(limits.get('wall_seconds'), 'capture wall limit')
        elapsed = finite(sampling.get('capture_elapsed_wall_seconds'), 'capture elapsed wall time')
        age = max(finite(world.age_seconds, 'world age'), game-finite(world.game_clock, 'source clock'))
        if not 0 <= age <= age_limit or not 0 <= elapsed < wall:
            raise ValueError('fresh capture with remaining wall time required')
        remaining = wall-elapsed-age
        if remaining_capture_wall_seconds is not None:
            declared = finite(remaining_capture_wall_seconds, 'declared capture remainder')
            if declared <= 0:
                raise ValueError('positive remaining capture time required')
            remaining = min(remaining, declared)
        duration = min(duration, remaining)
        if duration <= 0:
            raise ValueError('capture has no remaining shutdown time')
        own = frame.get('own_ship') or {}
        self._scope = BoundedTrainingScope(capture_id=limits.get('id'), session=frame.get('session'),
            battle_serial=frame.get('battle_serial'), build=str(frame.get('game_version', '')).split(',')[-1].strip(),
            own_parameter_id=(own.get('parameter_binding') or {}).get('parameter_id'), own_entity_id=own.get('uiId'),
            map_name=world.map_name, start_monotonic=mono, duration_seconds=duration,
            allowed_actions=(), max_source_age=age_limit,profile=FULL if limits.get('purpose')==FULL else SHORT,
            capture_purpose=limits.get('purpose'))
        self._scope.observe(world, frame, now_game=game, now_monotonic=mono)
        self._clock, self._stop_requested = clock, stop_requested
        self._limits, self._elapsed = deepcopy(limits), elapsed
        self._start, self._deadline = mono, mono+duration
        self._io = None
        self._last_sequence = self._last_signature = None
        self._receipts, self._false_frames = [], []
        self._state, self._failure = 'waiting_for_disabled', None
        self._last_observation = None
        self._binding = {'capture_id': limits['id'], 'session': frame['session'], 'battle_serial': frame['battle_serial'],
            'build': str(frame['game_version']).split(',')[-1].strip(), 'own_ui_id': own['uiId'],
            'own_parameter_id': own['parameter_binding']['parameter_id'], 'map_name': world.map_name}

    def _check_stop(self, explicit):
        if type(explicit) is not bool:
            raise ValueError('emergency-stop flag must be boolean')
        requested = self._stop_requested()
        if type(requested) is not bool:
            raise ValueError('emergency predicate must return a boolean')
        if explicit or requested:
            raise RuntimeError('secondary shutdown emergency stop requested')

    def _validate(self, world, frame, game, mono):
        if mono > self._deadline:
            raise TimeoutError('secondary shutdown deadline reached')
        self._scope.observe(world, frame, now_game=game, now_monotonic=mono)
        sampling = frame.get('probe_sampling') or {}
        if sampling.get('capture_limits') != self._limits:
            raise ValueError('capture limits changed during secondary shutdown')
        elapsed = finite(sampling.get('capture_elapsed_wall_seconds'), 'capture elapsed wall time')
        if elapsed < self._elapsed or elapsed >= self._limits['wall_seconds']:
            raise ValueError('secondary shutdown capture budget expired or regressed')
        self._elapsed = elapsed
        decoded = decode_secondary_state(frame)
        signature = (decoded['state'], decoded['enabled'], tuple(decoded['reasons']))
        if world.sequence == self._last_sequence and signature != self._last_signature:
            raise ValueError('secondary state changed within one source frame')
        return decoded, signature

    def step(self, world, frame, io, *, now_game, now_monotonic, emergency_stop_requested=False):
        if self._state == 'disabled':
            return self.status()
        if self._state == 'failed':
            raise RuntimeError('secondary shutdown already failed: '+self._failure)
        try:
            if hasattr(io, 'gate'):
                raise ValueError('original raw input owner required')
            if self._io is not None and self._io is not io:
                raise ValueError('secondary shutdown input owner changed')
            self._io = io
            self._check_stop(emergency_stop_requested)
            io.check()
            anchor_game = finite(now_game, 'game time')
            anchor_mono = finite(now_monotonic, 'monotonic anchor')
            mono = finite(self._clock(), 'current monotonic time')
            if mono < anchor_mono:
                raise ValueError('current monotonic time precedes shutdown anchor')
            game = anchor_game+mono-anchor_mono
            decoded, signature = self._validate(world, frame, game, mono)
            new_frame = world.sequence != self._last_sequence
            self._last_sequence, self._last_signature = world.sequence, signature
            self._last_observation = decoded
            if not new_frame:
                return self.status()
            if decoded['enabled'] is False:
                if self._receipts and world.sequence <= self._receipts[0]['source_sequence']:
                    return self.status()
                self._false_frames.append({'source_sequence': world.sequence, 'game_clock': world.game_clock,
                    'observed_at_monotonic': mono, 'enabled': False, 'own_ui_id': decoded['own_ui_id']})
                self._false_frames = self._false_frames[-2:]
                if len(self._false_frames) == 2:
                    self._state = 'disabled'
                return self.status()
            self._false_frames = []
            if decoded['enabled'] is not True or self._receipts:
                return self.status()
            # Recheck immediately before consuming the single permitted attempt.
            # The existing IO still performs its own focus/emergency check at down.
            self._check_stop(emergency_stop_requested)
            io.check()
            self._check_stop(emergency_stop_requested)
            mono = finite(self._clock(), 'pre-input monotonic time')
            game = anchor_game+mono-anchor_mono
            latest, _ = self._validate(world, frame, game, mono)
            if latest['enabled'] is not True:
                raise ValueError('secondary enable observation unavailable before input')
            receipt = {'number': 1, 'key': 'p', 'source_sequence': world.sequence, 'game_clock': world.game_clock,
                'reserved_at_monotonic': mono, 'enabled_before': True, 'input_inserted': False,
                'outcome_unverified': True, 'disabled_observed': False}
            self._receipts.append(receipt)
            io.key_pulse('p')
            receipt.update(input_inserted=True, outcome_unverified=False)
            return self.status()
        except Exception as error:
            self._state, self._failure = 'failed', str(error)
            self._false_frames = []
            self._scope.revoke(self._failure)
            # Release-only cleanup is safe after a stop/focus fault; never issue
            # P, neutralization keys, or a replacement input owner here.
            try:
                io.release_all()
            except Exception as cleanup:
                self._failure += '; release cleanup: '+str(cleanup)
            raise

    def status(self):
        return {'state': self._state, 'failure': self._failure, 'disabled_observed': self._state == 'disabled',
            'binding': deepcopy(self._binding), 'start_monotonic': self._start,
            'deadline_monotonic': self._deadline, 'maximum_key_inputs': 1,
            'reserved_key_inputs': len(self._receipts), 'input_receipts': deepcopy(self._receipts),
            'disabled_evidence': deepcopy(self._false_frames), 'last_observation': deepcopy(self._last_observation),
            'confirmation_requires_distinct_false_frames': 2,
            'authority': 'bounded disable-only own-secondary shutdown; no blind toggle or automatic enabling',
            'input_outcome_is_not_state_confirmation': True, 'weapon_release_authorized': False}
