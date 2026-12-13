"""Disable-only policy with the actual bounded sequencer and fake input backend."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace as NS
import unittest

from tests import test_training_scope as scope_fixtures
from tests.test_windows_input import Clock, FakeBackend
from wows_autopilot.secondary_state import SecondaryShutdown, decode_secondary_state
from wows_autopilot.windows_input import BoundedInput


class SecondaryStateTests(unittest.TestCase):
    def fixture(self, *, enabled=True, capture_remaining=None, **kwargs):
        clock, backend = Clock(), FakeBackend()
        clock.now = 50.
        io = BoundedInput(backend, lambda: clock.now, clock.sleep)
        f = NS(clock=clock, backend=backend, io=io, stop=False)
        self.sample(f, 1, 0, enabled)
        params = dict(authorized=True, now_game=100., now_monotonic=50.,
            stop_requested=lambda: f.stop, clock=lambda: clock.now,
            remaining_capture_wall_seconds=capture_remaining)
        params.update(kwargs)
        f.shutdown = SecondaryShutdown(f.world, f.frame, **params)
        return f

    def sample(self, f, seq, elapsed, enabled):
        f.world, f.frame = scope_fixtures.TrainingScopeTests().observation(seq, 100.+elapsed)
        f.frame['own_ship']['status'] = {'vehicle_id': 1000}
        g = f.frame['components']['global']
        g['selfVehicle'] = [{'entity_id': 10, 'data': {}}]
        g['camera'] = [{'entity_id': 99, 'data': {'observedShipId': 1000, 'observing': False}}]
        g['shipATBA'] = [{'entity_id': 10, 'data': {'enabled': enabled}}]
        f.frame['probe_sampling'].update(capture_limits={'id': 'capture-1', 'wall_seconds': 180., 'samples': 360},
            capture_elapsed_wall_seconds=20.+elapsed)
        f.clock.now = 50.+elapsed

    def step(self, f, **kwargs):
        return f.shutdown.step(f.world, f.frame, f.io,
            now_game=100.+f.clock.now-50., now_monotonic=f.clock.now, **kwargs)

    def test_decoder_accepts_only_bound_boolean_state(self):
        for enabled in (True, False, 0, 1):
            f = self.fixture(enabled=enabled)
            result = decode_secondary_state(f.frame)
            self.assertEqual(result['state'], 'decoded_secondary_state')
            self.assertIs(result['enabled'], bool(enabled))
            self.assertIs(type(result['raw_enabled']), type(enabled))
            self.assertEqual(result['raw_enabled'], enabled)
            self.assertTrue(result['enabled_polarity_live_verified'])
        for enabled in (None, 0., 1., 2, -1, '0', '1', 'false', {'unavailable': True}):
            f = self.fixture(enabled=enabled)
            self.assertIsNone(decode_secondary_state(f.frame)['enabled'])
            self.assertEqual(f.backend.events, [])

    def test_three_real_toggle_samples_verify_int01_and_own_entity_binding(self):
        folder = Path(__file__).resolve().parents[1]/'evidence/telemetry/trials/director-training-20261205T121409Z'
        for name, expected in (('secondary-off-before.json', False),
                               ('secondary-on-observed.json', True), ('secondary-off-after.json', False)):
            raw = json.loads((folder/name).read_text(encoding='utf-8'))
            decoded = decode_secondary_state(raw)
            self.assertIs(decoded['enabled'], expected)
            self.assertIs(type(decoded['raw_enabled']), int)
            self.assertEqual(decoded['own_ui_id'], raw['own_ship']['uiId'])
            self.assertTrue(decoded['component_binding_live_verified'])
            self.assertTrue(decoded['enabled_polarity_live_verified'])

    def test_live_validation_scope_is_not_promoted_to_other_builds(self):
        f = self.fixture(enabled=1)
        f.frame['game_version'] = '15,10,0,99999999'
        decoded = decode_secondary_state(f.frame)
        self.assertTrue(decoded['enabled'])
        self.assertFalse(decoded['enabled_polarity_live_verified'])

    def test_authority_and_duration_must_be_explicit_and_bounded(self):
        for changes in ({'authorized': False}, {'duration_seconds': 11.},
                        {'max_source_age': 1.}, {'stop_requested': None}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.fixture(**changes)

    def test_decoder_rejects_missing_duplicate_foreign_or_observing_ui(self):
        changes = [lambda g: g.pop('shipATBA'), lambda g: g['shipATBA'].append(copy.deepcopy(g['shipATBA'][0])),
            lambda g: g['shipATBA'][0].update(entity_id=20), lambda g: g['selfVehicle'][0].update(entity_id=20),
            lambda g: g['camera'][0]['data'].update(observing=True),
            lambda g: g['camera'][0]['data'].update(observedShipId=999)]
        for change in changes:
            f = self.fixture()
            change(f.frame['components']['global'])
            self.assertIsNone(decode_secondary_state(f.frame)['enabled'])

    def test_on_sends_p_once_and_requires_two_different_new_false_frames(self):
        f = self.fixture()
        self.assertEqual(f.backend.events, [])
        first = self.step(f)
        self.assertFalse(first['disabled_observed'])
        self.assertEqual(first['reserved_key_inputs'], 1)
        self.assertEqual(f.backend.events, [('key_down', 'p'), ('key_up', 'p')])
        self.assertFalse(self.step(f)['disabled_observed'])
        self.sample(f, 2, .5, False)
        self.assertFalse(self.step(f)['disabled_observed'])
        self.assertFalse(self.step(f)['disabled_observed'])
        self.sample(f, 3, 1., False)
        final = self.step(f)
        self.assertTrue(final['disabled_observed'])
        self.assertEqual([v['source_sequence'] for v in final['disabled_evidence']], [2, 3])
        self.assertEqual(len(f.backend.events), 2)

    def test_already_off_never_toggles_and_still_requires_two_false_frames(self):
        f = self.fixture(enabled=False)
        self.assertFalse(self.step(f)['disabled_observed'])
        self.sample(f, 2, .5, False)
        final = self.step(f)
        self.assertTrue(final['disabled_observed'])
        self.assertEqual(final['reserved_key_inputs'], 0)
        self.assertEqual(f.backend.events, [])

    def test_unknown_only_waits_until_fixed_deadline_without_canceling_raw_owner(self):
        f = self.fixture(enabled=None)
        for seq, elapsed in ((1, 0.), (2, 5.), (3, 9.9)):
            self.sample(f, seq, elapsed, None)
            self.assertFalse(self.step(f)['disabled_observed'])
        self.sample(f, 4, 10.01, None)
        with self.assertRaisesRegex(TimeoutError, 'deadline'):
            self.step(f)
        self.assertEqual(f.shutdown.status()['deadline_monotonic'], 60.)
        self.assertEqual(f.shutdown.status()['reserved_key_inputs'], 0)
        self.assertFalse(f.io.cancel.is_set())
        self.assertEqual(f.backend.events, [])

    def test_on_feedback_does_not_retry_an_unconfirmed_toggle(self):
        f = self.fixture()
        self.step(f)
        for seq in range(2, 8):
            self.sample(f, seq, seq*.5, True)
            self.step(f)
        self.assertEqual(f.shutdown.status()['reserved_key_inputs'], 1)
        self.assertEqual(f.backend.events, [('key_down', 'p'), ('key_up', 'p')])

    def test_unknown_or_true_interrupts_false_confirmation(self):
        f = self.fixture(enabled=False)
        self.step(f)
        self.sample(f, 2, .5, None)
        self.assertEqual(self.step(f)['disabled_evidence'], [])
        self.sample(f, 3, 1., False)
        self.assertFalse(self.step(f)['disabled_observed'])
        self.sample(f, 4, 1.5, False)
        self.assertTrue(self.step(f)['disabled_observed'])

    def test_capture_remainder_shortens_but_never_extends_deadline(self):
        f = self.fixture(enabled=None, capture_remaining=.6)
        self.assertEqual(f.shutdown.status()['deadline_monotonic'], 50.6)
        self.sample(f, 2, .61, True)
        with self.assertRaises(TimeoutError):
            self.step(f)
        self.assertEqual(f.backend.events, [])

    def test_changed_capture_battle_ship_or_limits_cannot_send_input(self):
        changes = [lambda f: f.frame['probe_sampling']['capture_limits'].update(id='other'),
            lambda f: f.frame.update(session='other'), lambda f: f.frame.update(battle_serial=2),
            lambda f: f.frame['own_ship'].update(uiId=99),
            lambda f: f.frame['probe_sampling']['capture_limits'].update(wall_seconds=300)]
        for change in changes:
            f = self.fixture()
            change(f)
            with self.assertRaises(ValueError):
                self.step(f)
            self.assertEqual(f.backend.events, [])

    def test_stale_frame_is_not_used_for_toggle(self):
        f = self.fixture()
        f.clock.now += .76
        with self.assertRaisesRegex(ValueError, 'expired'):
            self.step(f)
        self.assertEqual(f.backend.events, [])

    def test_same_frame_cannot_change_from_on_to_off_as_confirmation(self):
        f = self.fixture()
        self.step(f)
        f.frame['components']['global']['shipATBA'][0]['data']['enabled'] = False
        with self.assertRaisesRegex(ValueError, 'within one source frame'):
            self.step(f)
        self.assertFalse(f.shutdown.status()['disabled_observed'])

    def test_escape_or_focus_stop_emits_no_cleanup_keys(self):
        for kind in ('escape', 'focus', 'raw_cancel'):
            f = self.fixture()
            if kind == 'escape':
                f.stop = True
            elif kind == 'focus':
                f.backend.focused = False
            else:
                f.io.stop()
            with self.assertRaises(RuntimeError):
                self.step(f)
            self.assertEqual(f.backend.events, [])
            if kind == 'raw_cancel':
                self.assertTrue(f.io.cancel.is_set())

    def test_stop_arriving_during_precheck_cannot_toggle(self):
        f = self.fixture()
        original = f.io.check
        def changed():
            original()
            f.stop = True
        f.io.check = changed
        with self.assertRaisesRegex(RuntimeError, 'emergency'):
            self.step(f)
        self.assertEqual(f.backend.events, [])

    def test_transport_uncertainty_consumes_attempt_and_never_resets_cancel(self):
        f = self.fixture()
        f.backend.fail_event = 'key_down'
        with self.assertRaisesRegex(RuntimeError, 'transport failure'):
            self.step(f)
        status = f.shutdown.status()
        self.assertEqual(status['reserved_key_inputs'], 1)
        self.assertTrue(status['input_receipts'][0]['outcome_unverified'])
        self.assertTrue(f.io.cancel.is_set())
        self.assertFalse(status['disabled_observed'])
        with self.assertRaisesRegex(RuntimeError, 'already failed'):
            self.step(f)
        self.assertEqual(sum(e[0] == 'key_down' for e in f.backend.events), 1)
        self.assertEqual(f.io.held, [])

    def test_original_input_owner_must_be_preserved(self):
        f = self.fixture(enabled=None)
        self.step(f)
        f.io = BoundedInput(FakeBackend(), lambda: f.clock.now, f.clock.sleep)
        with self.assertRaisesRegex(ValueError, 'owner changed'):
            self.step(f)
        self.assertEqual(f.backend.events, [])


if __name__ == '__main__':
    unittest.main()
