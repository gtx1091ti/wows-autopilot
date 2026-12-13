"""Read-only training inactivity receipts and a short death-transition wait.

Neither signal establishes victory. Inactivity may include a disconnect. The
brief guard never treats an empty visible-enemy set as proof of an empty battle.
"""
from datetime import datetime, timezone
from math import isfinite

from .world_state import component_rows
from .training_profile import validate_profile_capture, ASYMMETRIC
from .training_scope import validate_asymmetric_battle_binding


def _finite(value):
    return type(value) in (int, float) and isfinite(value)


def _context(value):
    return (isinstance(value, (tuple, list)) and len(value) == 2 and
            isinstance(value[0], str) and bool(value[0]) and type(value[1]) is int and value[1] > 0)


def _utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not isinstance(value, datetime):
        raise ValueError('UTC timestamp unavailable')
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def classify_bound_battle_end(paused_status, pause_record, frame, world, *, capture_id, context,
                             limits, build, own_entity_id, own_parameter_id, map_name, now_utc,
                             max_status_age_seconds=2., max_frame_gap_seconds=1., profile=None, battle_binding=None):
    """Recognize only a fresh paired ``battle_not_active`` probe receipt.

    Current probe receipts omit battle/ship/map fields. Their binding therefore
    comes from the same one-shot capture/session plus its latest published full
    frame and sample counter. Any supplied newer explicit identity fields must
    also agree. A host-written final pause marker is not an original probe receipt.
    """
    reasons = []
    result = {'recognized': False, 'state': 'not_confirmed', 'reasons': reasons,
              'battle_outcome': 'unknown', 'victory_verified': False,
              'disconnect_distinguished': False, 'weapon_release_authorized': False,
              'gameplay_inputs_authorized': False}
    def require(condition, reason):
        if not condition:
            reasons.append(reason)
    try:
        if not all(isinstance(v, dict) for v in (paused_status, pause_record, frame, limits)):
            raise ValueError('complete original pause/status/frame/limits dictionaries required')
        if (not _context(context) or not isinstance(capture_id, str) or not capture_id or
                not isinstance(build, str) or not build or not isinstance(map_name, str) or not map_name or
                type(own_entity_id) is not int or own_entity_id <= 0 or
                type(own_parameter_id) is not int or own_parameter_id <= 0):
            raise ValueError('explicit original training binding required')
        if (not _finite(max_status_age_seconds) or not 0 < max_status_age_seconds <= 5 or
                not _finite(max_frame_gap_seconds) or not 0 < max_frame_gap_seconds <= 2):
            raise ValueError('bounded receipt freshness windows required')
        profile_caps = validate_profile_capture(profile, limits)
        formal_binding = None
        if profile_caps.name == ASYMMETRIC:
            formal_binding = validate_asymmetric_battle_binding(battle_binding, build=build, map_name=map_name)
        elif battle_binding is not None:
            raise ValueError('formal battle binding requires explicit asymmetric profile')
        wall, maximum = limits.get('wall_seconds'), limits.get('samples')
        if limits.get('id') != capture_id:
            raise ValueError('original bounded capture limits required')
        expected = {'state': 'paused', 'reason': 'battle_not_active', 'session': context[0],
                    'sampling_active': False, 'callback_cancel_requested_without_error': True}
        for name, value in expected.items():
            require(paused_status.get(name) == value and type(paused_status.get(name)) is type(value),
                    'paused_status_'+name+'_mismatch')
        paired = ('state', 'reason', 'session', 'utc', 'sampling_active',
                  'callback_cancel_requested_without_error', 'captured_samples',
                  'capture_elapsed_wall_seconds', 'capture_limits')
        require(all(name in pause_record and pause_record[name] == paused_status.get(name) and
                    type(pause_record[name]) is type(paused_status.get(name)) for name in paired),
                'original_probe_pause_and_status_do_not_match')
        require(paused_status.get('capture_limits') == limits, 'receipt_capture_limits_mismatch')
        now, stopped_at, frame_at = _utc(now_utc), _utc(paused_status.get('utc')), _utc(frame.get('utc'))
        status_age = (now-stopped_at).total_seconds()
        frame_gap = (stopped_at-frame_at).total_seconds()
        require(0 <= status_age <= max_status_age_seconds, 'paused_status_stale_or_future')
        require(0 <= frame_gap <= max_frame_gap_seconds, 'latest_active_frame_not_adjacent_to_pause')
        info = component_rows(frame, 'battleInfo')
        if formal_binding is not None:
            fields = ('battleType', 'battleTypeGameParamsId', 'mapName', 'scenario', 'isReplayPlaying')
            require(frame.get('schema') == 2 and frame.get('battle_started') is True and len(info) == 1 and
                    all(key in info[0] and info[0][key] == formal_binding[key] and
                        type(info[0][key]) is type(formal_binding[key]) for key in fields),
                    'bound_original_active_asymmetric_frame_required')
        else:
            require(frame.get('schema') == 2 and frame.get('battle_started') is True and len(info) == 1 and
                    info[0].get('battleType') == 'TrainingBattle' and info[0].get('scenario') == 'ST_Test' and
                    info[0].get('isReplayPlaying') is False and info[0].get('mapName') == map_name,
                    'bound_original_active_training_frame_required')
        require(type(frame.get('battle_serial')) is int and type(world.battle_serial) is int and
                (frame.get('session'), frame.get('battle_serial')) == tuple(context), 'frame_battle_context_mismatch')
        require(str(frame.get('game_version', '')).split(',')[-1].strip() == build, 'frame_build_mismatch')
        own = frame.get('own_ship') or {}
        require(own.get('uiId') == own_entity_id and
                (own.get('parameter_binding') or {}).get('parameter_id') == own_parameter_id,
                'frame_own_ship_mismatch')
        typed_own = [s for s in world.ships if s.own]
        require(len(typed_own) == 1 and typed_own[0].entity_id == own_entity_id and
                getattr(typed_own[0], 'parameter_id', None) == own_parameter_id,
                'typed_own_ship_mismatch')
        sequence, game_clock = frame.get('sequence'), frame.get('game_clock')
        require(type(sequence) is int and sequence > 0 and _finite(game_clock), 'invalid_latest_frame_identity')
        require((world.source_session, world.battle_serial, world.sequence, world.game_clock, world.own_id, world.map_name) ==
                (context[0], context[1], sequence, game_clock, own_entity_id, map_name), 'world_frame_identity_mismatch')
        require(_finite(world.age_seconds) and 0 <= world.age_seconds <= max_status_age_seconds+max_frame_gap_seconds,
                'typed_frame_stale_or_future')
        sampling = frame.get('probe_sampling') or {}
        require(sampling.get('capture_limits') == limits, 'frame_capture_limits_mismatch')
        samples = paused_status.get('captured_samples')
        before = sampling.get('capture_samples_before_frame')
        require(type(samples) is int and 0 < samples < maximum and type(before) is int and before >= 0 and
                samples == before+1 and type(sequence) is int and samples <= sequence,
                'receipt_does_not_match_latest_published_sample_or_limit_reached')
        elapsed, frame_elapsed = paused_status.get('capture_elapsed_wall_seconds'), sampling.get('capture_elapsed_wall_seconds')
        require(_finite(elapsed) and _finite(frame_elapsed) and 0 <= frame_elapsed <= elapsed < wall and
                elapsed-frame_elapsed <= max_frame_gap_seconds,
                'receipt_outside_original_wall_budget_or_frame_gap')
        explicit_identity = {'battle_serial': context[1], 'build': build, 'own_ui_id': own_entity_id,
            'own_parameter_id': own_parameter_id, 'map_name': map_name,
            'last_published_sequence': sequence, 'last_published_game_clock': game_clock}
        for name, value in explicit_identity.items():
            if name in paused_status or name in pause_record:
                require(paused_status.get(name) == value and pause_record.get(name) == value and
                        type(paused_status.get(name)) is type(value) and type(pause_record.get(name)) is type(value),
                        'explicit_terminal_'+name+'_mismatch')
        if not reasons:
            result.update(recognized=True, state='battle_inactive_outcome_unverified',
                training_profile=profile_caps.name,
                battle_binding=formal_binding,
                capture_id=capture_id, context=list(context), last_sequence=sequence,
                captured_samples=samples, capture_elapsed_wall_seconds=elapsed,
                receipt_age_seconds=status_age, latest_frame_to_pause_seconds=frame_gap,
                identity_basis='same one-shot capture/session, latest published sample counter, and explicit original world/frame/ship/map binding',
                explicit_terminal_identity_available=all(k in paused_status for k in explicit_identity),
                reason='bound_probe_reports_battle_not_active',
                interpretation='Do not send gameplay cleanup inputs; game outcome requires independent evidence.')
    except (ValueError, TypeError, KeyError, AttributeError, OSError) as error:
        reasons.append(str(error))
    return result


class BattleEndTransitionGuard:
    """One short wait after a newly observed enemy death, never a victory test."""
    def __init__(self, capture_id, context, max_hold_seconds=1.5):
        if not isinstance(capture_id, str) or not capture_id or not _context(context):
            raise ValueError('bound transition capture and context required')
        if not _finite(max_hold_seconds) or not 0 < max_hold_seconds <= 1.5:
            raise ValueError('transition hold must be within 1.5 seconds')
        self.capture_id, self.context, self.duration = capture_id, tuple(context), max_hold_seconds
        self._alive_ids, self._dead_ids = set(), set()
        self._roster_ids = set()
        self._roster_confirmations = 0
        self._hold = None
        self._sequence = self._game_clock = self._monotonic = self._binding = None

    def observe(self, world, frame, *, now_game, now_monotonic):
        if (not isinstance(frame, dict) or frame.get('battle_started') is not True or
                type(frame.get('battle_serial')) is not int or type(world.battle_serial) is not int or
                (frame.get('session'), frame.get('battle_serial')) != self.context or
                ((frame.get('probe_sampling') or {}).get('capture_limits') or {}).get('id') != self.capture_id or
                (world.source_session, world.battle_serial, world.sequence, world.game_clock) !=
                (self.context[0], self.context[1], frame.get('sequence'), frame.get('game_clock'))):
            raise ValueError('transition guard active world/frame/capture mismatch')
        if (not _finite(now_game) or not _finite(now_monotonic) or not _finite(world.game_clock) or
                not _finite(world.age_seconds) or not 0 <= world.age_seconds <= 1 or
                not 0 <= now_game-world.game_clock <= 1 or type(world.sequence) is not int):
            raise ValueError('transition guard requires a fresh finite observation')
        if self._sequence is not None and (world.sequence < self._sequence or world.game_clock < self._game_clock or
                                           now_monotonic < self._monotonic):
            raise ValueError('transition observation regressed')
        own = [s for s in world.ships if s.own]
        if len(own) != 1:
            raise ValueError('transition own ship unavailable')
        binding = (str(frame.get('game_version', '')), world.own_id, own[0].entity_id,
                   own[0].team_id, getattr(own[0], 'parameter_id', None), world.map_name)
        if self._binding is not None and self._binding != binding:
            raise ValueError('transition own/build/map binding changed')
        self._binding = binding
        new_frame = self._sequence is None or world.sequence > self._sequence
        if not new_frame and world.game_clock != self._game_clock:
            raise ValueError('transition source sequence changed clock')
        raw_visible = {s.get('uiId'): s for s in frame.get('visible_ships', []) if type(s.get('uiId')) is int}
        living, dead, unknown = set(), set(), set()
        for ship in world.ships:
            if ship.own or ship.team_id == own[0].team_id or ship.entity_id not in raw_visible:
                continue
            raw = raw_visible[ship.entity_id]
            raw_alive = raw.get('alive')
            health = (frame.get('components', {}).get('visible_entities', {}).get(str(ship.entity_id), {}).get('health') or {})
            zero_hp = type(ship.hp) in (int, float) and ship.hp == 0
            explicit_dead = type(raw_alive) in (bool, int) and raw_alive == 0 or health.get('isAlive') is False or zero_hp
            if explicit_dead:
                dead.add(ship.entity_id)
            elif type(raw_alive) in (bool, int) and raw_alive == 1 and ship.alive:
                living.add(ship.entity_id)
            else:
                unknown.add(ship.entity_id)
        newly_dead = (dead & self._alive_ids)-self._dead_ids if new_frame else set()
        if new_frame:
            self._alive_ids.update(living)
            self._dead_ids.update(dead)
            # A vanishing marker or a shrinking roster never completes the set.
            # Require the full original roster twice. Remember old IDs if a
            # subsequent frame is partial, or a previously hidden ship appears.
            roster = {r['ui_id'] for r in frame.get('roster_parameters', []) or []
                      if isinstance(r, dict) and type(r.get('ui_id')) is int and
                      type(r.get('team_id')) is int and r['team_id'] != own[0].team_id}
            previous = self._roster_ids.copy()
            self._roster_ids.update(roster | living | dead | unknown)
            if self._roster_ids != previous:
                self._roster_confirmations = 0
            if roster and roster == self._roster_ids:
                self._roster_confirmations += 1
        reason = 'no_new_death_transition'
        if living:
            self._hold = None
            reason = 'visible_living_enemy_resumes_normal_strategy'
        elif self._hold is not None and (now_game >= self._hold['until_game'] or now_monotonic >= self._hold['until_monotonic']):
            self._hold = None
            reason = 'bounded_transition_wait_expired_resume_search'
        elif newly_dead and not unknown and self._hold is None:
            self._hold = {'started_game': now_game, 'started_monotonic': now_monotonic,
                          'until_game': now_game+self.duration, 'until_monotonic': now_monotonic+self.duration,
                          'trigger_dead_ids': sorted(newly_dead)}
        if self._hold is not None:
            reason = 'brief_wait_for_explicit_battle_inactive_receipt'
        self._sequence, self._game_clock, self._monotonic = world.sequence, world.game_clock, now_monotonic
        return {'hold_inputs': self._hold is not None, 'state': 'awaiting_terminal_status' if self._hold else 'continue_strategy',
                'reason': reason, 'source_sequence': world.sequence, 'newly_observed_dead_ids': sorted(newly_dead),
                'visible_living_enemy_ids': sorted(living), 'unknown_visible_enemy_ids': sorted(unknown),
                'hold': dict(self._hold) if self._hold else None,
                'roster_count': len(self._roster_ids),
                'roster_eliminated': bool(self._hold and self._roster_confirmations >= 2 and
                    self._roster_ids and self._roster_ids <= self._dead_ids and not living and not unknown),
                'victory_verified': False, 'hidden_enemies_absent_verified': False,
                'gameplay_inputs_authorized': False}
