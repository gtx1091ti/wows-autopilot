"""Observed main-ammunition selection, with bounded request/acknowledgment state.

This module never sends input. A declared keymap produces a semantic request
for a caller-owned MockIO or separately authorized adapter. Selection ACK is
not proof of loaded ammunition, reload completion, aiming or permission to fire.
"""
from .client_data import profile as client_profile
from copy import deepcopy

from .fleet_weapons import BUILD, shell_type
from .fixed_training import frame_binding
from .world_state import number
from .weapon_ui import decode_main_ui


def _alive(value):
    return type(value) in (bool, int) and value == 1


class AmmunitionFeedback:
    def __init__(self, keymap=None, *, acknowledgment_timeout=3., max_observation_age=.75,
                 max_lease=1.5, ui_schema=None):
        if (not number(acknowledgment_timeout) or not .25 <= acknowledgment_timeout <= 10 or
                not number(max_observation_age) or not 0 < max_observation_age <= 2 or
                not number(max_lease) or not 0 < max_lease <= 1.5):
            raise ValueError('bounded ammunition timing required')
        self.keymap = self._keymap(keymap)
        self.ui_schema = deepcopy(ui_schema)
        self.timeout = float(acknowledgment_timeout)
        self.max_age = float(max_observation_age)
        self.max_lease = float(max_lease)
        self.context = None
        self._seen_contexts = set()
        self._last = None
        self._proposal = None
        self.pending = None
        self.blocked_reason = None
        self.observed_ammo = self.observed_ammo_id = None
        self.reload_validation_requirement = None
        self._reload_seen = {}
        self._gun_states = {}
        self._ammo_types = {}
        self._serial = 0
        self.last_reason = 'not_observed'

    @staticmethod
    def _keymap(value):
        if value is None:
            return None
        if not isinstance(value, dict) or not isinstance(value.get('source'), str) or not value['source'].strip():
            raise ValueError('explicit ammunition keymap source required')
        if not isinstance(value.get('build'), str) or not value['build']:
            raise ValueError('keymap client build required')
        if type(value.get('ship_parameter_id')) is not int or value['ship_parameter_id'] <= 0:
            raise ValueError('keymap own ship identity required')
        if type(value.get('native_verified', False)) is not bool:
            raise ValueError('keymap native verification must be explicit boolean')
        if value.get('native_verified') and not value.get('verification_evidence'):
            raise ValueError('verified keymap requires evidence reference')
        bindings = value.get('bindings')
        if not isinstance(bindings, dict) or set(bindings) != {'AP', 'HE'}:
            raise ValueError('explicit AP and HE bindings required')
        for binding in bindings.values():
            if not isinstance(binding, dict) or binding.get('key') not in tuple(str(k) for k in range(1, 10)):
                raise ValueError('declared numeric ammunition key required')
            if type(binding.get('presses')) is not int or binding['presses'] not in (1, 2):
                raise ValueError('one or two explicit ammunition key presses required')
            if binding.get('semantics') not in ('select', 'force_reload'):
                raise ValueError('declared selection or force-reload semantics required')
            if binding['semantics'] == 'force_reload' and binding['presses'] != 2:
                raise ValueError('force-reload mapping must explicitly declare its two presses')
            if binding['semantics'] == 'select' and binding['presses'] != 1:
                raise ValueError('selection-only mapping must explicitly declare one press')
        if bindings['AP']['key'] == bindings['HE']['key']:
            raise ValueError('AP and HE keys must differ')
        known = value.get('ammo_ids', {})
        if not isinstance(known, dict) or any(k not in ('AP', 'HE') or type(v) is not int or v <= 0 for k, v in known.items()):
            raise ValueError('invalid declared ammunition identities')
        return deepcopy(value)

    def _observation(self, world, frame, now):
        if (frame.get('session') != world.source_session or frame.get('battle_serial') != world.battle_serial or
                frame.get('sequence') != world.sequence or frame.get('game_clock') != world.game_clock):
            raise ValueError('ammunition world/frame identity mismatch')
        if (not world.source_session or type(world.battle_serial) is not int or
                type(world.sequence) is not int or world.sequence < 0 or not number(world.game_clock) or
                not number(now) or not 0 <= now-world.game_clock <= self.max_age):
            raise ValueError('stale or invalid ammunition observation')
        age = getattr(world, 'age_seconds', 0.)
        if not number(age) or not 0 <= age <= self.max_age:
            raise ValueError('stale ammunition wall-clock observation')
        own_ships = [s for s in world.ships if s.own]
        own = own_ships[0] if len(own_ships) == 1 else None
        raw = frame.get('own_ship') or {}
        if (own is None or raw.get('uiId') != own.entity_id or
                getattr(world, 'own_id', own.entity_id) != own.entity_id or raw.get('teamId') != own.team_id):
            raise ValueError('ammunition own ship binding mismatch')
        build = str(frame.get('game_version', '')).split(',')[-1]
        ship_id = raw.get('parameter_binding', {}).get('parameter_id')
        if getattr(own, 'parameter_id', None) is not None and own.parameter_id != ship_id:
            raise ValueError('ammunition typed/raw own parameter binding mismatch')
        if self.keymap and (build != self.keymap['build'] or ship_id != self.keymap['ship_parameter_id']):
            raise ValueError('ammunition keymap build or ship binding mismatch')
        own_alive = own.alive and own.hp != 0 and _alive(raw.get('alive'))
        fire = raw.get('fire_control') or {}
        selected = fire.get('selected_ammo_ids', {}).get('main')
        parameters = fire.get('ammo_parameters', {}).get('main') or {}
        ammo = parameters.get('ammoType')
        problem = None
        if type(selected) is not int or selected <= 0:
            problem = 'selected_main_ammo_identity_unavailable'
        elif parameters.get('id') != selected:
            problem = 'selected_ammo_and_parameters_identity_disagree'
        elif ammo not in ('AP', 'HE') and not (
                ammo == 'CS' and self.keymap is None and client_profile.calibrated(build,BUILD) and
                type(ship_id) is int and (shell_type(ship_id, selected) == ammo or
                    frame_binding(self.ui_schema,frame) is not None)):
            # A catalogued SAP observation carries no AP/HE key binding.
            problem = 'selected_main_ammo_type_unknown'
        elif self.keymap and self.keymap.get('ammo_ids', {}).get(ammo, selected) != selected:
            problem = 'selected_ammo_disagrees_with_declared_identity'
        return {'context': (world.source_session, world.battle_serial), 'sequence': world.sequence,
                'clock': world.game_clock, 'now': now, 'own_id': own.entity_id, 'own_alive': bool(own_alive),
                'ammo': ammo if problem is None and own_alive else None,
                'ammo_id': selected if problem is None and own_alive else None,
                'problem': problem or (None if own_alive else 'own_ship_unavailable')}

    def _require_reload_validation(self, observation, *, after_frame, expected_ammo=None, reason):
        self._serial += 1
        self.reload_validation_requirement = {
            'token': f'{observation["context"][0]}/{observation["context"][1]}/reload/{self._serial}',
            'context': list(observation['context']), 'after_frame': after_frame,
            'expected_ammo': expected_ammo, 'observed_ammo_id': observation['ammo_id'],
            'reason': reason, 'selection_is_not_loaded_ammunition': True}
        self._reload_seen = {}

    def observe(self, world, frame, now):
        """Accept current actual observations; never infer selection from a key."""
        observed = self._observation(world, frame, now)
        events = []
        if observed['context'] != self.context:
            if observed['context'] in self._seen_contexts:
                raise ValueError('ammunition observation returned to a retired battle context')
            if self.pending:
                events.append({'kind': 'ammunition_request_context_cancelled', 'request': deepcopy(self.pending),
                               'invalidate_main_final': True})
            self.context = observed['context']; self._seen_contexts.add(self.context)
            self.pending = self._proposal = self._last = None
            self.blocked_reason = None; self.reload_validation_requirement = None
            self._reload_seen = {}; self._ammo_types = {}
            self._gun_states = {}
            self.observed_ammo = self.observed_ammo_id = None
        if self._last:
            if observed['sequence'] < self._last['sequence'] or observed['clock'] < self._last['clock']:
                raise ValueError('ammunition observation moved backwards')
            if observed['sequence'] == self._last['sequence']:
                fields = ('clock', 'own_id', 'own_alive', 'ammo', 'ammo_id', 'problem')
                if any(observed[k] != self._last[k] for k in fields):
                    raise ValueError('ammunition data changed within the same observation frame')
        new_frame = self._last is None or observed['sequence'] > self._last['sequence']
        if observed['ammo_id'] is not None:
            old_type = self._ammo_types.get(observed['ammo_id'])
            if old_type is not None and old_type != observed['ammo']:
                raise ValueError('same ammunition identity changed type within a battle')
            self._ammo_types[observed['ammo_id']] = observed['ammo']
        if new_frame and observed['ammo_id'] is not None and self.observed_ammo_id is not None and observed['ammo_id'] != self.observed_ammo_id:
            pending_match = self.pending and observed['ammo'] == self.pending['desired_ammo'] and (
                self.pending.get('desired_ammo_id') is None or observed['ammo_id'] == self.pending['desired_ammo_id'])
            # F can change the projectile ID while all mounts remain READY.
            # Invalidate the old aim below, but don't demand a fictitious reload
            # or clear any existing reload proof owed by a real ammo switch.
            mode_change = False
            if self.observed_ammo == observed['ammo'] == 'CS' and not self.pending:
                from .fixed_ammo import sap_pair
                own = frame['own_ship']
                pair = sap_pair(own['parameter_binding']['parameter_id'])
                detail = own['fire_control']['ammo_parameters']['main']
                mode_change = ({s.ammo for s in pair} == {self.observed_ammo_id, observed['ammo_id']}
                               and any(s.matches(detail) for s in pair))
            if not mode_change and (self.reload_validation_requirement is None or not pending_match):
                self._require_reload_validation(observed, after_frame=self._last['sequence'],
                    expected_ammo=observed['ammo'], reason='observed_ammunition_change')
            events.append({'kind': 'observed_ammunition_changed', 'from_ammo_id': self.observed_ammo_id,
                'to_ammo_id': observed['ammo_id'], 'ammo': observed['ammo'], 'source_frame': observed['sequence'],
                'invalidate_main_final': True, 'loaded_ammunition_verified': False})
        if observed['ammo_id'] is not None:
            self.observed_ammo, self.observed_ammo_id = observed['ammo'], observed['ammo_id']
        if self.pending:
            if not observed['own_alive']:
                events.append({'kind': 'ammunition_request_failed', 'reason': 'own_ship_unavailable',
                    'request': deepcopy(self.pending), 'invalidate_main_final': True})
                self.pending = None; self.blocked_reason = 'own_ship_unavailable'
            elif new_frame and observed['sequence'] > self.pending['source_frame']:
                expected_id = self.pending.get('desired_ammo_id')
                if observed['ammo'] == self.pending['desired_ammo'] and (expected_id is None or observed['ammo_id'] == expected_id):
                    events.append({'kind': 'ammunition_selection_acknowledged', 'request': deepcopy(self.pending),
                        'source_frame': observed['sequence'], 'ammo_id': observed['ammo_id'],
                        'loaded_ammunition_verified': False, 'requires_reload_ui_revalidation': True})
                    if self.reload_validation_requirement:
                        self.reload_validation_requirement['observed_ammo_id'] = observed['ammo_id']
                    self.pending = None
                elif now-self.pending['submitted_at'] >= self.timeout:
                    events.append({'kind': 'ammunition_request_failed', 'reason': 'selection_ack_timeout',
                        'request': deepcopy(self.pending), 'invalidate_main_final': True})
                    self.pending = None; self.blocked_reason = 'selection_ack_timeout'
        if new_frame and self.ui_schema:
            ui = decode_main_ui(frame, self.ui_schema)
            if ui['state'] == 'decoded_ui_observation':
                for gun in ui['guns']:
                    previous = self._gun_states.get(gun['ui_gun_id'])
                    # An old RELOAD still showing after the request is not
                    # evidence that the ammunition-change reload restarted.
                    new_cycle = gun['state_name'] == 'SWITCHING_AMMO' or (
                        gun['state_name'] == 'RELOAD' and previous == 'READY')
                    if (self.reload_validation_requirement and
                            observed['sequence'] > self.reload_validation_requirement['after_frame'] and new_cycle):
                        self._reload_seen[gun['ui_gun_id']] = observed['sequence']
                    self._gun_states[gun['ui_gun_id']] = gun['state_name']
        self._last = observed
        self.last_reason = self.blocked_reason or ('awaiting_selection_ack' if self.pending else observed['problem'] or 'observed')
        return {**self.status(), 'events': events, 'invalidate_main_final': any(e.get('invalidate_main_final', False) for e in events)}

    def _lease(self, lease, world, frame, now):
        if not isinstance(lease, dict):
            return 'main_target_lease_missing'
        context = world.source_session+'/'+str(world.battle_serial)
        if lease.get('context') != context or type(lease.get('source_frame')) is not int or lease.get('source_frame') != world.sequence:
            return 'main_target_lease_context_or_frame_mismatch'
        issued, expires = lease.get('issued_at'), lease.get('expires_at')
        if (not number(issued) or not number(expires) or issued > now or now-issued > self.max_age or
                expires <= now or not 0 < expires-issued <= self.max_lease):
            return 'main_target_lease_expired_or_invalid'
        target_id = lease.get('target_id')
        if type(target_id) is not int:
            return 'main_target_unavailable'
        own = next(s for s in world.ships if s.own)
        valid = any(s.entity_id == target_id and s.alive and not s.own and s.team_id != own.team_id for s in world.ships)
        raw_valid = any(s.get('uiId') == target_id and _alive(s.get('alive')) and s.get('teamId') != own.team_id
                        for s in frame.get('visible_ships', []))
        return None if valid and raw_valid else 'main_target_not_currently_observed_enemy'

    def propose(self, world, frame, now, desired_ammo, lease):
        self.observe(world, frame, now)
        reason = self.blocked_reason or ('awaiting_selection_ack' if self.pending else None)
        reason = reason or ('keymap_not_declared' if self.keymap is None else None)
        reason = reason or ('desired_ammo_unavailable' if desired_ammo not in ('AP', 'HE') else None)
        reason = reason or self._last['problem'] or self._lease(lease, world, frame, now)
        if reason:
            self._proposal = None; self.last_reason = reason; return None
        if self._last['ammo'] == desired_ammo:
            self._proposal = None; self.last_reason = 'observed_selection_matches_request'; return None
        if self.reload_validation_requirement:
            self._proposal = None; self.last_reason = 'post_change_reload_validation_pending'; return None
        binding = self.keymap['bindings'][desired_ammo]
        identity = (world.sequence, lease['target_id'], desired_ammo, lease['expires_at'])
        if self._proposal is None or self._proposal['_identity'] != identity:
            self._serial += 1
            action = {'kind': 'ammunition', 'name': 'main_ammo',
                'request_id': f'{world.source_session}/{world.battle_serial}/ammo/{self._serial}',
                'context': lease['context'], 'source_frame': world.sequence, 'target_id': lease['target_id'],
                'issued_at': now, 'expires_at': lease['expires_at'],
                'desired_ammo': desired_ammo, 'desired_ammo_id': self.keymap.get('ammo_ids', {}).get(desired_ammo),
                'observed_ammo': self._last['ammo'], 'observed_ammo_id': self._last['ammo_id'],
                'key': binding['key'], 'presses': binding['presses'], 'input_semantics': binding['semantics'],
                'keymap_source': self.keymap['source'], 'keymap_native_verified': self.keymap.get('native_verified', False),
                'invalidate_main_final': True, 'requires_new_frame_confirmation': True,
                'requires_reload_ui_revalidation': True, 'loaded_ammunition_verified': False,
                'native_input_authorized': False, 'weapon_release_authorized': False, 'input_sent': False}
            self._proposal = {'_identity': identity, 'action': action}
        self.last_reason = 'ammunition_selection_request_prepared'
        return deepcopy(self._proposal['action'])

    def submitted(self, action, world, frame, now):
        """Mark a single attempted insertion; caller must invalidate final aim.

        Mark before insertion when the backend may partially fail. An unknown
        outcome is not retried: it must be reconciled by a newer observation.
        """
        self.observe(world, frame, now)
        if self.pending or self.blocked_reason:
            raise ValueError('ammunition request already pending or blocked')
        if not self._proposal or action != self._proposal['action']:
            raise ValueError('ammunition action was not the current prepared request')
        problem = self._lease(action, world, frame, now)
        if problem:
            raise ValueError(problem)
        if self._last['ammo_id'] != action['observed_ammo_id'] or self._last['ammo'] != action['observed_ammo']:
            raise ValueError('ammunition observation changed before submission')
        self.pending = {**deepcopy(action), 'submitted_at': now, 'input_attempt_registered': True}
        self._proposal = None
        self._require_reload_validation(self._last, after_frame=world.sequence,
            expected_ammo=action['desired_ammo'], reason='ammunition_input_attempted')
        self.last_reason = 'awaiting_selection_ack'
        return {'invalidate_main_final': True, 'requires_reload_ui_revalidation': True,
                'request_id': action['request_id'], 'native_input_authorized': False,
                'weapon_release_authorized': False}

    def acknowledge_reload_validation(self, world, frame, now, *, ammo_id):
        """Explicitly satisfy the sticky post-change UI-cycle requirement.

        This still does not validate a ballistic solution or authorize firing.
        All present, non-destroyed UI main mounts must have shown a new
        post-change READY->RELOAD transition or SWITCHING_AMMO, and must now be
        READY. An already-running old reload and an invented timer do not count.
        """
        self.observe(world, frame, now)
        if self.pending or self.blocked_reason or self.reload_validation_requirement is None:
            raise ValueError('no completed selection awaiting reload validation')
        if self.ui_schema is None:
            raise ValueError('versioned main UI schema required for reload validation')
        if type(ammo_id) is not int or self._last['ammo_id'] != ammo_id:
            raise ValueError('reload validation ammunition identity mismatch')
        expected = self.reload_validation_requirement['expected_ammo']
        if expected is not None and self._last['ammo'] != expected:
            raise ValueError('reload validation selected type differs from request')
        ui = decode_main_ui(frame, self.ui_schema)
        if ui['state'] != 'decoded_ui_observation':
            raise ValueError('current own main UI binding unavailable')
        required = [g for g in ui['guns'] if g['state_name'] != 'DESTROYED']
        if not required or any(g['reload_ready_from_ui'] is not True or g['ui_gun_id'] not in self._reload_seen for g in required):
            raise ValueError('post-change reload-to-ready evidence incomplete')
        token = self.reload_validation_requirement['token']
        self.reload_validation_requirement = None; self._reload_seen = {}
        return {'kind': 'ammunition_reload_ui_revalidated', 'requirement_token': token,
                'context': world.source_session+'/'+str(world.battle_serial), 'source_frame': world.sequence,
                'ammo_id': ammo_id, 'ui_mount_ids': [g['ui_gun_id'] for g in required],
                'weapon_release_authorized': False, 'native_input_authorized': False,
                'remaining_requirements': ['current ballistic/aim solution', 'current target lease', 'current mounted readiness and clearance']}

    def validate_pending_input(self, action, world, frame, now):
        """Recheck an attempted semantic request before each recording/input pulse.

        This is only validation; it never grants native input permission.
        """
        observed=self._observation(world,frame,now)
        if self.blocked_reason or not self.pending or self.pending.get('request_id')!=action.get('request_id'):
            raise ValueError('ammunition input request no longer pending')
        if any(self.pending.get(k)!=action.get(k) for k in action):
            raise ValueError('ammunition input request changed')
        problem=self._lease(action,world,frame,now)
        if problem:raise ValueError(problem)
        if observed['problem'] or observed['ammo_id']!=action.get('observed_ammo_id'):
            raise ValueError('ammunition input observation changed or unavailable')
        return {'request_id':action['request_id'],'checked_game_clock':now,'native_input_authorized':False}

    def status(self):
        return {'context': list(self.context) if self.context else None,
                'state': 'blocked' if self.blocked_reason else 'awaiting_selection_ack' if self.pending else
                         'reload_validation_required' if self.reload_validation_requirement else 'observing',
                'observed_ammo': self._last['ammo'] if self._last else None,
                'observed_ammo_id': self._last['ammo_id'] if self._last else None,
                'last_known_ammo': self.observed_ammo, 'last_known_ammo_id': self.observed_ammo_id,
                'observation_problem': self._last['problem'] if self._last else 'not_observed',
                'pending': deepcopy(self.pending), 'blocked_reason': self.blocked_reason,
                'reload_validation_required': self.reload_validation_requirement is not None,
                'reload_validation_requirement': deepcopy(self.reload_validation_requirement),
                'reason': self.last_reason, 'keymap_declared': self.keymap is not None,
                'keymap_native_verified': bool(self.keymap and self.keymap.get('native_verified', False)),
                'loaded_ammunition_verified': False, 'weapon_release_authorized': False,
                'native_input_authorized': False}
