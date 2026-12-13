"""Archived terminal receipts plus explicitly synthetic original-pause pairs."""
import copy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import unittest

from wows_autopilot.training_terminal import BattleEndTransitionGuard, classify_bound_battle_end
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.training_profile import FULL, SHORT

ROOT = Path(__file__).resolve().parents[1]
TRIAL = ROOT / 'evidence/telemetry/trials/director-training-20261205T122843Z'


def utc(value):
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


class TrainingTerminalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.status = json.loads((TRIAL/'final-paused-status.json').read_text(encoding='utf-8'))
        cls.archived_pause = json.loads((TRIAL/'final-pause.json').read_text(encoding='utf-8'))
        cls.final_frame = json.loads((TRIAL/'final-snapshot.json').read_text(encoding='utf-8'))
        cls.frames = {f['sequence']: f for f in [json.loads(line) for line in
            (TRIAL/'director-frames.jsonl').read_text(encoding='utf-8').splitlines()]}

    def fixture(self):
        status, frame = copy.deepcopy(self.status), copy.deepcopy(self.final_frame)
        now = utc(status['utc'])+timedelta(seconds=.1)
        world = WorldBuilder().build(frame, now)
        # This is an EXPLICIT reconstruction of what stop_sampling writes to
        # both files, not an assertion that the original pause was archived.
        synthetic_original_pause = copy.deepcopy(status)
        kwargs = dict(capture_id=TRIAL.name, context=(frame['session'], frame['battle_serial']),
            limits=copy.deepcopy(status['capture_limits']), build='13699633', own_entity_id=25461,
            own_parameter_id=4074714928, map_name='IDS_SPACES/00_CO_OCEAN', now_utc=now)
        return status, synthetic_original_pause, frame, world, kwargs

    def test_actual_archived_host_marker_is_not_relabelled_as_original_probe_pause(self):
        status, _, frame, world, kwargs = self.fixture()
        result = classify_bound_battle_end(status, self.archived_pause, frame, world, **kwargs)
        self.assertFalse(result['recognized'])
        self.assertIn('original_probe_pause_and_status_do_not_match', result['reasons'])

    def test_explicitly_reconstructed_original_pair_recognizes_inactive_not_victory(self):
        status, pause, frame, world, kwargs = self.fixture()
        result = classify_bound_battle_end(status, pause, frame, world, **kwargs)
        self.assertTrue(result['recognized'])
        self.assertEqual(result['state'], 'battle_inactive_outcome_unverified')
        self.assertEqual(result['last_sequence'], 271)
        self.assertEqual(result['captured_samples'], 271)
        self.assertFalse(result['victory_verified'])
        self.assertFalse(result['disconnect_distinguished'])
        self.assertFalse(result['explicit_terminal_identity_available'])
        self.assertFalse(result['gameplay_inputs_authorized'])

    def test_user_pause_budget_stop_and_other_reasons_cannot_be_terminal(self):
        for reason in ('persistent_pause_requested', 'capture_limit_reached', 'battle_quit_during_capture',
                       'battle_changed_during_capture', 'director_training_finished', 'unknown'):
            with self.subTest(reason=reason):
                status, pause, frame, world, kwargs = self.fixture()
                status['reason'] = pause['reason'] = reason
                self.assertFalse(classify_bound_battle_end(status, pause, frame, world, **kwargs)['recognized'])

    def test_full_battle_receipt_needs_explicit_matching_profile_and_original_limits(self):
        status, pause, frame, world, kwargs = self.fixture()
        limits = {'id': TRIAL.name, 'purpose': FULL, 'wall_seconds': 900, 'samples': 1800}
        for record in (status, pause):
            record['capture_limits'] = copy.deepcopy(limits)
            record['captured_samples'] = 1000
            record['capture_elapsed_wall_seconds'] = 500.
        frame['sequence'] = 1000
        frame['probe_sampling'].update(capture_limits=copy.deepcopy(limits),
            capture_samples_before_frame=999, capture_elapsed_wall_seconds=499.9)
        world = replace(world, sequence=1000)
        kwargs['limits'] = limits
        self.assertFalse(classify_bound_battle_end(status, pause, frame, world, **kwargs)['recognized'])
        self.assertFalse(classify_bound_battle_end(status, pause, frame, world, profile=SHORT, **kwargs)['recognized'])
        result = classify_bound_battle_end(status, pause, frame, world, profile=FULL, **kwargs)
        self.assertTrue(result['recognized'])
        self.assertEqual(result['training_profile'], FULL)
        self.assertFalse(result['victory_verified'])
        status['capture_elapsed_wall_seconds'] = pause['capture_elapsed_wall_seconds'] = 900.
        self.assertFalse(classify_bound_battle_end(status, pause, frame, world, profile=FULL, **kwargs)['recognized'])

    def test_full_profile_cannot_relabel_an_old_short_capture_receipt(self):
        status, pause, frame, world, kwargs = self.fixture()
        self.assertFalse(classify_bound_battle_end(status, pause, frame, world, profile=FULL, **kwargs)['recognized'])

    def test_pause_and_status_types_must_match_not_only_python_equality(self):
        for field, value in (('sampling_active', 0), ('callback_cancel_requested_without_error', 1),
                             ('captured_samples', 271.)):
            with self.subTest(field=field):
                status, pause, frame, world, kwargs = self.fixture()
                pause[field] = value
                self.assertFalse(classify_bound_battle_end(status, pause, frame, world, **kwargs)['recognized'])

    def test_stale_future_foreign_or_limit_exhausted_status_is_rejected(self):
        for variant in ('stale', 'future', 'session', 'capture', 'sample_limit', 'wall_limit'):
            with self.subTest(variant=variant):
                status, pause, frame, world, kwargs = self.fixture()
                if variant == 'stale': kwargs['now_utc'] += timedelta(seconds=3)
                elif variant == 'future': kwargs['now_utc'] = utc(status['utc'])-timedelta(seconds=.1)
                elif variant == 'session': status['session'] = pause['session'] = 'another-session'
                elif variant == 'capture':
                    status['capture_limits']['id'] = pause['capture_limits']['id'] = 'other-capture'
                elif variant == 'sample_limit': status['captured_samples'] = pause['captured_samples'] = 600
                else: status['capture_elapsed_wall_seconds'] = pause['capture_elapsed_wall_seconds'] = 300.
                self.assertFalse(classify_bound_battle_end(status, pause, frame, world, **kwargs)['recognized'])

    def test_latest_sample_context_build_ship_map_and_active_frame_are_required(self):
        mutations = [lambda f: f.update(battle_serial=2), lambda f: f.update(battle_serial=True),
            lambda f: f.update(game_version='15,11,0,999'), lambda f: f.update(battle_started=False),
            lambda f: f['own_ship'].update(uiId=1),
            lambda f: f['own_ship']['parameter_binding'].update(parameter_id=1),
            lambda f: f['components']['global']['battleInfo'][0]['data'].update(mapName='other'),
            lambda f: f['probe_sampling'].update(capture_samples_before_frame=269)]
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                status, pause, frame, world, kwargs = self.fixture()
                mutate(frame)
                self.assertFalse(classify_bound_battle_end(status, pause, frame, world, **kwargs)['recognized'])
        status, pause, frame, world, kwargs = self.fixture()
        older_world = replace(world, sequence=270)
        self.assertFalse(classify_bound_battle_end(status, pause, frame, older_world, **kwargs)['recognized'])

    def test_optional_explicit_terminal_identity_cannot_contradict_binding(self):
        status, pause, frame, world, kwargs = self.fixture()
        status['battle_serial'] = pause['battle_serial'] = 2
        result = classify_bound_battle_end(status, pause, frame, world, **kwargs)
        self.assertFalse(result['recognized'])
        self.assertIn('explicit_terminal_battle_serial_mismatch', result['reasons'])

    def guard(self):
        return BattleEndTransitionGuard(TRIAL.name, (self.final_frame['session'], 1))

    def observe(self, guard, sequence, *, frame=None, game_offset=0., mono_offset=0.):
        frame = copy.deepcopy(frame or self.frames[sequence])
        world = WorldBuilder().build(frame, utc(frame['utc']))
        return guard.observe(world, frame, now_game=world.game_clock+game_offset,
                             now_monotonic=world.game_clock+mono_offset)

    def test_actual_268_to_269_death_holds_270_without_claiming_victory(self):
        guard = self.guard()
        self.assertFalse(self.observe(guard, 268)['hold_inputs'])
        first = self.observe(guard, 269)
        self.assertTrue(first['hold_inputs'])
        self.assertEqual(first['newly_observed_dead_ids'], [38658])
        second = self.observe(guard, 270)
        self.assertTrue(second['hold_inputs'])
        self.assertEqual(second['hold'], first['hold'])
        self.assertEqual(second['newly_observed_dead_ids'], [])
        self.assertFalse(second['victory_verified'])
        self.assertFalse(second['hidden_enemies_absent_verified'])

    def test_repeated_dead_frames_do_not_extend_hold_or_restart_after_expiry(self):
        guard = self.guard()
        self.observe(guard, 268)
        first = self.observe(guard, 269)
        self.observe(guard, 270)
        latest = self.observe(guard, 271)
        self.assertEqual(latest['hold']['until_monotonic'], first['hold']['until_monotonic'])
        expired = self.observe(guard, 271, game_offset=.6, mono_offset=.6)
        self.assertFalse(expired['hold_inputs'])
        self.assertIn('expired_resume_search', expired['reason'])
        self.assertFalse(self.observe(guard, 271, game_offset=.7, mono_offset=.7)['hold_inputs'])

    def test_wall_clock_expiry_is_sufficient_even_when_game_clock_does_not_advance(self):
        guard = self.guard()
        self.observe(guard, 268)
        self.observe(guard, 269)
        self.assertFalse(self.observe(guard, 269, mono_offset=1.5)['hold_inputs'])

    def test_existing_dead_or_merely_disappeared_enemy_does_not_trigger_wait(self):
        guard = self.guard()
        self.assertFalse(self.observe(guard, 269)['hold_inputs'])
        guard = self.guard()
        self.observe(guard, 268)
        vanished = copy.deepcopy(self.frames[269])
        vanished['visible_ships'] = [s for s in vanished['visible_ships'] if s['uiId'] != 38658]
        vanished['components']['visible_entities'].pop('38658', None)
        self.assertFalse(self.observe(guard, 269, frame=vanished)['hold_inputs'])

    def test_visible_living_enemy_immediately_cancels_wait(self):
        guard = self.guard()
        self.observe(guard, 268)
        self.observe(guard, 269)
        frame = copy.deepcopy(self.frames[270])
        living = copy.deepcopy(next(s for s in self.frames[268]['visible_ships'] if s['uiId'] == 38658))
        living['uiId'] = 999
        frame['visible_ships'].append(living)
        frame['components']['visible_entities']['999'] = copy.deepcopy(self.frames[268]['components']['visible_entities']['38658'])
        result = self.observe(guard, 270, frame=frame)
        self.assertFalse(result['hold_inputs'])
        self.assertEqual(result['visible_living_enemy_ids'], [999])

    def test_foreign_capture_and_time_regression_do_not_reuse_guard(self):
        guard = self.guard()
        self.observe(guard, 268)
        frame = copy.deepcopy(self.frames[269])
        frame['probe_sampling']['capture_limits']['id'] = 'different'
        with self.assertRaisesRegex(ValueError, 'mismatch'):
            self.observe(guard, 269, frame=frame)
        with self.assertRaisesRegex(ValueError, 'regressed'):
            self.observe(guard, 267)


if __name__ == '__main__':
    unittest.main()
