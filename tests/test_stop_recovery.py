"""Neutral-controls recovery with real feedback/sequencing and a fake backend."""
from types import SimpleNamespace as NS
import unittest

from tests import test_training_scope as scope_fixtures
from tests import test_windows_input as input_fixtures
from wows_autopilot.stop_recovery import StopRecovery
from wows_autopilot.control_rollout import Controls
from wows_autopilot.windows_input import BoundedInput


class StopRecoveryTests(unittest.TestCase):
    def fixture(self, *, telegraph=4, rudder=2, speed=15., angle=.4, elapsed=20., **kwargs):
        clock = input_fixtures.Clock()
        clock.now = 50.
        backend = input_fixtures.FakeBackend()
        io = BoundedInput(backend, lambda: clock.now, clock.sleep)
        f = NS(clock=clock, backend=backend, io=io, stop=False, initial_elapsed=elapsed)
        self.sample(f, 1, 0., telegraph, rudder, speed, angle)
        args = dict(authorized=True, now_game=100., now_monotonic=50.,
                    stop_requested=lambda: f.stop, clock=lambda: clock.now)
        args.update(kwargs)
        f.recovery = StopRecovery.from_observation(f.world, f.frame, **args)
        return f

    def sample(self, f, seq, elapsed, telegraph=0, rudder=0, speed=0., angle=0.):
        f.world, f.frame = scope_fixtures.TrainingScopeTests().observation(seq, 100.+elapsed)
        f.world.telegraph, f.world.rudder_command = telegraph, rudder
        f.world.speed_knots, f.world.rudder_radians = speed, angle
        f.frame['components']['global']['cruise'] = [
            {'data': {'type': 0, 'state': telegraph, 'value': speed}},
            {'data': {'type': 1, 'state': rudder, 'value': angle}}]
        f.frame['probe_sampling'].update(capture_limits={'id': 'capture-1', 'wall_seconds': 180., 'samples': 360},
                                        capture_elapsed_wall_seconds=f.initial_elapsed+elapsed)
        f.clock.now = 50.+elapsed

    def step(self, f, **kwargs):
        return f.recovery.step(f.world, f.frame, f.io, now_game=100.+f.clock.now-50.,
                               now_monotonic=f.clock.now, **kwargs)

    def test_no_implicit_input_and_explicit_authority_limits_required(self):
        f = self.fixture()
        self.assertEqual(f.backend.events, [])
        for changes in ({'authorized': False}, {'duration_seconds': 121}, {'max_key_inputs': 13},
                        {'max_key_inputs': True}, {'stop_requested': None}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.fixture(**changes)

    def test_incremental_commands_acknowledged_at_most_once_per_second(self):
        f = self.fixture()
        self.step(f)
        self.sample(f, 2, .5, 3, 2, 15., .4)
        self.step(f)
        self.assertEqual(len(f.recovery.status()['input_receipts']), 1)
        for seq, elapsed, gear, rudder in ((3, 1., 3, 2), (4, 2., 2, 2), (5, 3., 1, 2),
                                         (6, 4., 0, 2), (7, 5., 0, 1)):
            self.sample(f, seq, elapsed, gear, rudder, 10., .3)
            self.step(f)
        self.sample(f, 8, 6., 0, 0, 3., .1)
        self.assertFalse(self.step(f)['stopped_observed'])
        self.sample(f, 9, 10., 0, 0, .04, 0.)
        self.assertFalse(self.step(f)['stopped_observed'])
        self.sample(f, 10, 10.5, 0, 0, .03, 0.)
        result = self.step(f)
        self.assertTrue(result['stopped_observed'])
        self.assertEqual([r['key'] for r in result['input_receipts']], ['s', 's', 's', 's', 'q', 'q'])
        times = [r['reserved_at_monotonic'] for r in result['input_receipts']]
        self.assertTrue(all(b-a >= 1 for a, b in zip(times, times[1:])))
        self.assertEqual([e['source_sequence'] for e in result['stopped_evidence']], [9, 10])
        self.assertEqual(f.io.held, [])

    def test_confirmed_grounding_neutral_drift_at_deadline_is_not_a_stop(self):
        f=self.fixture(telegraph=0,rudder=0,speed=-.192,angle=0.,duration_seconds=2.,confirmed_grounding=True)
        self.step(f)
        for seq,elapsed in ((2,1.),(3,1.5),(4,2.05)):
            self.sample(f,seq,elapsed,0,0,-.192,0.)
            result=self.step(f)
        self.assertEqual(result['state'],'grounded_drift')
        self.assertFalse(result['stopped_observed'])
        self.assertEqual(result['input_receipts'],[])
        self.assertEqual([r['sequence'] for r in result['neutral_drift_evidence']],[2,3])

    def test_reverse_and_negative_rudder_are_neutralized_without_overshoot(self):
        f = self.fixture(telegraph=-1, rudder=-1, speed=-5., angle=-.2)
        self.step(f)
        self.sample(f, 2, 1., 0, -1, -4., -.1)
        result = self.step(f)
        self.assertEqual([r['key'] for r in result['input_receipts']], ['w', 'e'])
        self.assertFalse(result['stopped_observed'])

    def test_repeated_same_frame_does_not_confirm_stopped_twice(self):
        f = self.fixture(telegraph=0, rudder=0, speed=0., angle=0.)
        self.assertFalse(self.step(f)['stopped_observed'])
        f.clock.now += .1
        self.assertFalse(self.step(f)['stopped_observed'])
        self.sample(f, 2, .5)
        self.assertTrue(self.step(f)['stopped_observed'])
        self.assertEqual(f.backend.events, [])

    def test_neutral_receipt_never_proves_speed_or_actual_rudder_has_stopped(self):
        f = self.fixture(telegraph=1, rudder=0, speed=10., angle=0.)
        self.assertFalse(self.step(f)['stopped_observed'])
        self.sample(f, 2, 1., 0, 0, 9., 0.)
        self.assertFalse(self.step(f)['stopped_observed'])
        self.sample(f, 3, 2., 0, 0, 0., .2)
        self.assertFalse(self.step(f)['stopped_observed'])
        self.assertEqual(len(f.recovery.status()['input_receipts']), 1)

    def test_speed_threshold_is_strict_and_interrupted_confirmation_resets(self):
        f = self.fixture(telegraph=0, rudder=0, speed=.05, angle=0.)
        self.assertEqual(self.step(f)['stopped_evidence'], [])
        self.sample(f, 2, .5, speed=.04)
        self.assertEqual(len(self.step(f)['stopped_evidence']), 1)
        self.sample(f, 3, 1., speed=.06)
        self.assertEqual(self.step(f)['stopped_evidence'], [])
        self.sample(f, 4, 1.5, speed=.03)
        self.assertFalse(self.step(f)['stopped_observed'])
        self.sample(f, 5, 2., speed=.03)
        self.assertTrue(self.step(f)['stopped_observed'])

    def test_recovery_can_outlive_strategy_lease_but_not_120_seconds(self):
        f = self.fixture()
        self.sample(f, 2, 3., 4, 2, 15., .4)
        self.assertEqual(self.step(f)['reserved_key_inputs'], 1)
        self.assertEqual(f.recovery.status()['deadline_monotonic'], 170.)
        self.sample(f, 3, 120.1, 3, 2, 1., .1)
        with self.assertRaisesRegex(ValueError, 'deadline'):
            self.step(f)
        self.assertFalse(f.recovery.status()['stopped_observed'])

    def test_remaining_capture_wall_time_caps_recovery_even_if_declared_larger(self):
        f = self.fixture(elapsed=175., remaining_capture_wall_seconds=500.)
        self.assertEqual(f.recovery.status()['deadline_monotonic'], 55.)
        self.sample(f, 2, 5.1)
        with self.assertRaises(ValueError):
            self.step(f)
        self.assertEqual(f.backend.events, [])

    def test_stale_frame_fails_without_input_or_retry(self):
        f = self.fixture()
        f.clock.now = 50.8
        with self.assertRaisesRegex(ValueError, 'source expired'):
            self.step(f)
        self.assertFalse(f.recovery.status()['stopped_observed'])
        self.assertEqual(f.recovery.status()['state'], 'failed')
        self.sample(f, 2, 1.)
        with self.assertRaisesRegex(RuntimeError, 'already failed'):
            self.step(f)
        self.assertEqual(f.backend.events, [])

    def test_slow_foreground_check_cannot_send_against_expired_frame(self):
        f = self.fixture()
        original = f.backend.assert_target
        checks = []
        def slow_check():
            original()
            checks.append(True)
            if len(checks) == 2:
                f.clock.now += .8
        f.backend.assert_target = slow_check
        with self.assertRaisesRegex(ValueError, 'source expired'):
            self.step(f)
        self.assertEqual(f.backend.events, [])
        self.assertEqual(f.recovery.status()['reserved_key_inputs'], 0)

    def test_cross_capture_battle_build_map_and_own_ship_are_rejected(self):
        mutations = [lambda f: f.frame['probe_sampling']['capture_limits'].update(id='other'),
            lambda f: f.frame.update(session='other'), lambda f: f.frame.update(battle_serial=2),
            lambda f: f.frame.update(game_version='15,10,0,1'),
            lambda f: f.frame['components']['global']['battleInfo'][0]['data'].update(mapName='other'),
            lambda f: f.frame['own_ship'].update(uiId=999),
            lambda f: f.frame['own_ship']['parameter_binding'].update(parameter_id=999)]
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                f = self.fixture()
                mutation(f)
                with self.assertRaises(ValueError):
                    self.step(f)
                self.assertEqual(f.backend.events, [])
                self.assertFalse(f.recovery.status()['stopped_observed'])

    def test_capture_budget_cannot_be_extended_or_rewound(self):
        for mutation in ('extend', 'rewind'):
            with self.subTest(mutation=mutation):
                f = self.fixture()
                if mutation == 'extend':
                    f.frame['probe_sampling']['capture_limits']['wall_seconds'] = 300
                else:
                    f.frame['probe_sampling']['capture_elapsed_wall_seconds'] = 19
                with self.assertRaises(ValueError):
                    self.step(f)
                self.assertEqual(f.backend.events, [])

    def test_missing_actual_state_or_typed_raw_disagreement_rejected(self):
        for change in ('missing', 'mismatch'):
            with self.subTest(change=change):
                f = self.fixture()
                if change == 'missing':
                    f.world.rudder_radians = None
                else:
                    f.world.telegraph = 3
                with self.assertRaises(ValueError):
                    self.step(f)
                self.assertEqual(f.backend.events, [])

    def test_unacknowledged_command_is_not_blindly_repeated(self):
        f = self.fixture()
        self.step(f)
        self.sample(f, 2, 1., 4, 2, 15., .4)
        self.step(f)
        self.assertEqual(len(f.recovery.status()['input_receipts']), 1)
        self.sample(f, 3, 3.1, 4, 2, 15., .4)
        self.step(f)  # First timeout waits for the next distinct observation.
        self.assertEqual(len(f.recovery.status()['input_receipts']), 1)
        self.sample(f, 4, 4., 4, 0, 15., .3)
        self.step(f)
        self.sample(f, 5, 7.5, 4, -1, 12., .2)
        with self.assertRaisesRegex(RuntimeError, 'axis unresponsive twice: telegraph'):
            self.step(f)
        self.assertEqual(len(f.recovery.status()['input_receipts']), 2)
        self.assertFalse(f.recovery.status()['stopped_observed'])

    def test_pending_director_rudder_ack_before_recomputing_throttle(self):
        f=self.fixture(telegraph=-1,rudder=1,pending_command=('rudder',Controls(-1,2),0,49.98))
        self.assertFalse(self.step(f)['input_receipts'])
        self.sample(f,2,.5,0,2,15.,.2)
        self.assertFalse(self.step(f)['input_receipts'])
        self.sample(f,3,1.,0,2,14.,.3)
        result=self.step(f)
        self.assertEqual([r['key'] for r in result['input_receipts']],['q'])
        self.assertTrue(result['ack_events'][0]['acknowledged'])

    def test_other_axis_can_change_during_recovery_throttle_ack(self):
        f=self.fixture(telegraph=-1,rudder=1)
        self.step(f)
        self.sample(f,2,.5,-1,2,16.,-.05)
        self.step(f)
        self.sample(f,3,1.,0,2,15.,.02)
        result=self.step(f)
        self.assertEqual([r['key'] for r in result['input_receipts']],['w','q'])
        self.assertTrue(result['ack_events'][0]['acknowledged'])

    def test_key_budget_is_consumed_before_possible_partial_input(self):
        f = self.fixture()
        f.backend.fail_event = 'key_down'
        with self.assertRaisesRegex(RuntimeError, 'transport'):
            self.step(f)
        result = f.recovery.status()
        self.assertEqual(result['reserved_key_inputs'], 1)
        self.assertFalse(result['input_receipts'][0]['input_inserted'])
        self.assertTrue(result['input_receipts'][0]['outcome_unverified'])
        self.assertFalse(result['stopped_observed'])
        self.assertEqual(f.io.held, [])

    def test_exhausted_budget_stops_further_keys_after_ack(self):
        f = self.fixture(max_key_inputs=1)
        self.step(f)
        self.sample(f, 2, 1., 3, 2, 12., .3)
        with self.assertRaisesRegex(RuntimeError, 'budget exhausted'):
            self.step(f)
        self.assertEqual(sum(e[0]=='key_down' for e in f.backend.events), 1)

    def test_focus_loss_and_cancelled_io_are_never_bypassed(self):
        for kind in ('focus', 'cancel'):
            with self.subTest(kind=kind):
                f = self.fixture()
                if kind == 'focus':
                    f.backend.focused = False
                else:
                    f.io.stop()
                with self.assertRaises(RuntimeError):
                    self.step(f)
                self.assertEqual(f.backend.events, [])
                self.assertFalse(f.recovery.status()['stopped_observed'])

    def test_escape_or_f12_predicate_stops_before_input(self):
        for explicit in (False, True):
            with self.subTest(explicit=explicit):
                f = self.fixture()
                f.stop = not explicit
                with self.assertRaisesRegex(RuntimeError, 'emergency stop'):
                    self.step(f, emergency_stop_requested=explicit)
                self.assertEqual(f.backend.events, [])
                self.assertTrue(f.io.cancel.is_set())

    def test_emergency_or_focus_loss_during_pulse_releases_and_never_claims_stop(self):
        for kind in ('emergency', 'focus'):
            with self.subTest(kind=kind):
                f = self.fixture()
                f.clock.callback = lambda: setattr(f, 'stop', True) if kind == 'emergency' else setattr(f.backend, 'focused', False)
                with self.assertRaises(RuntimeError):
                    self.step(f)
                self.assertEqual(f.io.held, [])
                self.assertFalse(f.recovery.status()['stopped_observed'])
                self.assertEqual(sum(e[0]=='key_down' for e in f.backend.events), 1)

    def test_replacing_raw_owner_or_unwrapping_strategy_io_is_forbidden(self):
        f = self.fixture()
        self.step(f)
        other = self.fixture()
        with self.assertRaisesRegex(ValueError, 'owner changed'):
            f.recovery.step(f.world, f.frame, other.io, now_game=100.06, now_monotonic=f.clock.now)
        self.assertTrue(f.io.cancel.is_set())
        self.assertEqual(other.backend.events, [])
        f = self.fixture()
        wrapped = NS(gate=object(), raw=f.io, stop=f.io.stop, release_all=f.io.release_all)
        with self.assertRaisesRegex(ValueError, 'raw input owner'):
            f.recovery.step(f.world, f.frame, wrapped, now_game=100., now_monotonic=50.)
        self.assertEqual(f.backend.events, [])


if __name__ == '__main__':
    unittest.main()
