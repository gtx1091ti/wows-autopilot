"""Exercise scoped input with the real bounded sequencer and no OS backend."""
import copy
from types import SimpleNamespace as NS
import unittest

from tests import test_training_scope as scope_fixtures
from tests import test_windows_input as input_fixtures
from wows_autopilot.training_execution import TrainingExecutionGate, ObservationLeaseExpired
from wows_autopilot.windows_input import BoundedInput


class TrainingExecutionTests(unittest.TestCase):
    def test_game_clock_expiry_defers_the_current_order_without_input(self):
        # Live battle 13: fire on a lease that expired a few ms earlier ended the battle; it now waits for a new order.
        f=self.fixture()
        f.gate.anchor_game=f.gate.lease.effective_expires_at+.01
        for action in ('navigation','camera','fire'):
            with self.assertRaises(ObservationLeaseExpired):
                f.gate.require(action,decision=f.gate.decision)
        for action,decision in [('camera',{})]:
            with self.assertRaises(ValueError) as caught:f.gate.require(action,decision=decision)
            self.assertNotIsInstance(caught.exception,ObservationLeaseExpired)
        self.assertEqual(f.backend.events,[])

    def fixture(self, *, target='20', expiry=102., accept=True, **scope_changes):
        scope, world, frame, proposal = scope_fixtures.TrainingScopeTests().fixture(**scope_changes)
        world.ships[0].team_id = 1
        world.ships += (NS(entity_id=20, own=False, alive=True, team_id=2),)
        world.telegraph = 0
        world.rudder_command = 0
        proposal['execution'].update(fireTarget=target, steeringProposal={'gear': 2, 'rudder': -1})
        proposal['expiresAt'] = expiry
        focus = None if target is None else int(target)
        decision = {'foundation': {'proposal': proposal}, 'focus_id': focus,
                    'navigation': {'control': {'telegraph': 2, 'rudder': -1}},
                    'weapon_preparation': {'orders': [{'weapon': 'main', 'target_id': focus, 'expires_at': 102.}],
                                           'view_task': {'weapon': 'main', 'target_id': focus} if focus else None}}
        clock = input_fixtures.Clock()
        clock.now = 50.
        backend = input_fixtures.FakeBackend()
        raw = BoundedInput(backend, lambda: clock.now, clock.sleep)
        gate = TrainingExecutionGate(scope, clock=lambda: clock.now)
        gate.observe(world, frame, 100., clock.now)
        if accept:
            gate.accept(decision)
        return NS(scope=scope, world=world, frame=frame, decision=decision, proposal=proposal,
                  clock=clock, backend=backend, raw=raw, gate=gate, io=gate.wrap(raw))

    def new_observation(self, f, sequence, game_clock, monotonic):
        world, frame = scope_fixtures.TrainingScopeTests().observation(sequence, game_clock)
        world.ships[0].team_id = 1
        world.ships += (NS(entity_id=20, own=False, alive=True, team_id=2),)
        world.telegraph = 0
        world.rudder_command = 0
        f.clock.now = monotonic
        f.gate.observe(world, frame, game_clock, monotonic)
        return world, frame

    def authorize(self, f, key='w'):
        report = {'allowed': True, 'proposed_key': key, 'source_sequence': f.gate.world.sequence,
                  'context': [f.gate.world.source_session, f.gate.world.battle_serial],
                  'observed_game_clock': f.gate.world.game_clock,
                  'validation_game_clock': f.gate.times()['now_game'],
                  'desired_controls': dict(f.gate.accepted_controls)}
        f.gate.authorize_navigation(key, report)
        return report

    def test_accept_caps_main_order_to_original_scope_lease(self):
        f = self.fixture()
        order = f.decision['weapon_preparation']['orders'][0]
        self.assertEqual(order['expires_at'], 101.5)
        self.assertEqual(f.decision['training_lease']['expires_at'], 102.)
        self.assertEqual(f.decision['training_lease']['effective_expires_at'], 101.5)
        self.assertTrue(f.decision['training_experiment'])
        self.assertEqual(f.backend.events, [])

    def test_accept_rejects_target_different_from_strategic_target(self):
        f = self.fixture(accept=False)
        f.decision['focus_id'] = 21
        f.decision['weapon_preparation']['orders'][0]['target_id'] = 21
        with self.assertRaisesRegex(ValueError, 'target differs'):
            f.gate.accept(f.decision)
        self.assertEqual(f.backend.events, [])
        self.assertFalse(f.gate.current())

    def test_accept_rejects_controls_different_from_strategic_proposal(self):
        f = self.fixture(accept=False)
        f.decision['navigation']['control']['rudder'] = 1
        with self.assertRaisesRegex(ValueError, 'controls differ'):
            f.gate.accept(f.decision)
        self.assertEqual(f.backend.events, [])

    def test_accept_rejects_local_main_order_replacing_global_target(self):
        f = self.fixture(accept=False)
        f.decision['weapon_preparation']['orders'][0]['target_id'] = 21
        with self.assertRaisesRegex(ValueError, 'main order differs'):
            f.gate.accept(f.decision)
        self.assertEqual(f.backend.events, [])

    def test_raw_input_or_another_gate_cannot_pass_scoped_owner_check(self):
        f = self.fixture()
        other = self.fixture()
        for attempted in (f.raw, other.io):
            with self.subTest(attempted=type(attempted).__name__), self.assertRaisesRegex(ValueError, 'input owner'):
                f.gate.require('camera', io=attempted)
        self.assertEqual(f.backend.events, [])

    def test_other_decision_object_cannot_reuse_accepted_lease(self):
        f = self.fixture()
        with self.assertRaisesRegex(ValueError, 'lease unavailable'):
            f.gate.require('camera', decision=copy.deepcopy(f.decision), io=f.io)
        self.assertEqual(f.backend.events, [])

    def test_original_expiry_blocks_mouse_after_fresh_observation(self):
        f = self.fixture()
        self.new_observation(f, 2, 101.6, 51.6)
        with self.assertRaisesRegex(ValueError, 'lease unavailable'):
            f.io.aim_step(20, -10)
        self.assertEqual(f.backend.events, [])

    def test_accepting_cached_proposal_on_new_frame_does_not_renew_it(self):
        f = self.fixture()
        old_lease = f.gate.lease
        self.new_observation(f, 2, 101., 51.)
        f.gate.accept(f.decision)
        self.assertIs(f.gate.lease, old_lease)
        self.new_observation(f, 3, 101.6, 51.6)
        with self.assertRaisesRegex(ValueError, 'proposal expired'):
            f.gate.accept(f.decision)
        with self.assertRaises(ValueError):
            f.io.click()
        self.assertEqual(f.backend.events, [])
        self.assertEqual(f.scope.budget['reserved']['physical_clicks'], 0)

    def test_stale_source_blocks_camera_even_while_proposal_is_current(self):
        f = self.fixture()
        f.clock.now = 50.76
        self.assertTrue(f.gate.current())
        with self.assertRaisesRegex(ValueError, 'source expired'):
            f.io.aim_step(10, 0)
        self.assertEqual(f.backend.events, [])

    def test_none_target_can_navigate_but_cannot_fire(self):
        f = self.fixture(target=None)
        self.authorize(f)
        f.io.key_pulse('w')
        self.assertEqual(f.backend.events, [('key_down', 'w'), ('key_up', 'w')])
        before = list(f.backend.events)
        with self.assertRaisesRegex(ValueError, 'main-fire hold'):
            f.io.click()
        self.assertEqual(f.backend.events, before)
        self.assertEqual(f.scope.budget['reserved'], {'navigation_inputs': 1, 'fire_events': 0, 'physical_clicks': 0, 'secondary_locks': 0})

    def test_only_navigation_and_camera_keys_are_admitted(self):
        f = self.fixture(max_navigation_inputs=8)
        self.authorize(f)
        for key in ('w', 'shift', 'x'):
            f.io.key_pulse(key)
        self.assertEqual([e[1] for e in f.backend.events if e[0] == 'key_down'],
                         ['w', 'shift', 'x'])
        self.assertEqual(f.scope.budget['reserved']['navigation_inputs'], 1)
        before = list(f.backend.events)
        for key in ('a', 'd', '1', '2', 't', 'r', 'p', 'escape', 'alt', 'f4'):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'key outside'):
                f.io.key_pulse(key)
        self.assertEqual(f.backend.events, before)

    def test_navigation_without_fresh_path_permit_never_reaches_backend(self):
        f = self.fixture()
        with self.assertRaisesRegex(ValueError, 'navigation permit'):
            f.io.key_pulse('w')
        self.assertEqual(f.backend.events, [])
        self.assertEqual(f.scope.budget['reserved']['navigation_inputs'], 0)

    def test_clearance_for_opposite_controls_cannot_authorize_navigation(self):
        f = self.fixture()
        report = self.authorize(f)
        report['desired_controls']['telegraph'] = -1
        with self.assertRaisesRegex(ValueError, 'does not match'):
            f.gate.authorize_navigation('w', report)
        with self.assertRaisesRegex(ValueError, 'navigation permit'):
            f.io.key_pulse('s')
        self.assertEqual(f.backend.events, [])

    def test_new_frame_invalidates_old_path_permit(self):
        f = self.fixture()
        self.authorize(f)
        self.new_observation(f, 2, 100.1, 50.1)
        with self.assertRaisesRegex(ValueError, 'navigation permit'):
            f.io.key_pulse('w')
        self.assertEqual(f.backend.events, [])

    def test_path_permit_expires_before_strategic_lease(self):
        f = self.fixture()
        self.authorize(f)
        f.clock.now = 50.16
        self.assertTrue(f.gate.current())
        with self.assertRaisesRegex(ValueError, 'navigation permit'):
            f.io.key_pulse('w')
        self.assertEqual(f.backend.events, [])

    def test_navigation_permit_is_one_use_and_cannot_repeat_at_camera_frequency(self):
        f = self.fixture()
        self.authorize(f)
        f.io.key_pulse('w')
        with self.assertRaisesRegex(ValueError, 'navigation permit'):
            f.io.key_pulse('w')
        self.authorize(f)
        with self.assertRaisesRegex(ValueError, 'interval'):
            f.io.key_pulse('w')
        self.assertEqual(f.backend.events, [('key_down', 'w'), ('key_up', 'w')])

    def test_navigation_hold_cancels_fire_but_preserves_strategic_target(self):
        f = self.fixture()
        f.decision['navigation']['execution_hold'] = True
        with self.assertRaisesRegex(ValueError, 'safety maneuver'):
            f.io.click()
        self.assertEqual(f.decision['focus_id'], 20)
        self.assertEqual(f.backend.events, [])

    def test_camera_only_permission_rejects_navigation_before_raw_io(self):
        f = self.fixture(allowed_actions=('camera',), fire_modes=(), max_navigation_inputs=0,
                         max_fire_events=0, max_clicks=0)
        f.io.aim_step(20, 10)
        before = list(f.backend.events)
        with self.assertRaisesRegex(ValueError, 'action outside'):
            f.io.key_pulse('w')
        self.assertEqual(f.backend.events, before)

    def test_single_fire_permission_does_not_enable_double_click(self):
        f = self.fixture(fire_modes=('single',))
        with self.assertRaisesRegex(ValueError, 'fire mode outside'):
            f.io.double_click()
        self.assertEqual(f.backend.events, [])
        self.assertEqual(f.scope.budget['reserved']['physical_clicks'], 0)

    def test_salvo_is_one_event_two_clicks_with_per_press_checks(self):
        f = self.fixture()
        progress, checks = {}, []
        f.io.double_click(progress=progress, before_press=lambda: checks.append(f.clock.now))
        self.assertEqual(f.backend.events, [('mouse_down', 'left'), ('mouse_up', 'left')]*2)
        self.assertEqual(len(checks), 2)
        self.assertTrue(progress['sequence_complete'])
        self.assertEqual(f.scope.budget['reserved'], {'navigation_inputs': 0, 'fire_events': 1, 'physical_clicks': 2, 'secondary_locks': 0})
        self.assertEqual(len(f.gate.receipts), 1)
        self.assertEqual(f.raw.held, [])

    def test_second_click_expiry_preserves_partial_receipt_and_full_reservation(self):
        f = self.fixture(expiry=100.06)
        progress = {}
        with self.assertRaisesRegex(ValueError, 'lease unavailable'):
            f.io.double_click(progress=progress)
        self.assertEqual(f.backend.events, [('mouse_down', 'left'), ('mouse_up', 'left')])
        self.assertEqual(progress['mouse_downs_confirmed'], 1)
        self.assertEqual(progress['completed_clicks'], 1)
        self.assertFalse(progress['sequence_complete'])
        self.assertEqual(f.scope.budget['reserved']['physical_clicks'], 2)
        self.assertEqual(f.scope.budget['reserved']['fire_events'], 1)
        self.assertFalse(f.raw.cancel.is_set())
        # Expected lease expiry ends this firing attempt. A separate caller
        # may still use this input owner for authorized neutral-control recovery.
        f.raw.key_pulse('s')
        self.assertEqual(sum(e[0] == 'mouse_down' for e in f.backend.events), 1)
        self.assertEqual(f.raw.held, [])

    def test_torpedo_mode_blocks_each_main_press_and_keeps_navigation(self):
        f = self.fixture()
        data = f.gate.frame['components']['global']['selfVehicle'][0]['data']
        data['selectedWeapon'] = 0  # stayed zero throughout the Ocean round trip
        def switch():
            if f.clock.now >= 50.05:
                data['weapon_controller']['selectedWeapon'] = 2
        f.clock.callback = switch
        progress = {}
        with self.assertRaisesRegex(ValueError, 'main weapon mode'):
            f.io.double_click(progress=progress)
        self.assertEqual(progress['completed_clicks'], 1)
        self.assertFalse(f.raw.cancel.is_set())
        f.gate.require('navigation', io=f.io)
        for controller in (None, {}, {'selectedWeapon': False}, {'selectedWeapon': 2}):
            data['weapon_controller'] = controller
            with self.assertRaisesRegex(ValueError, 'main weapon mode'):
                f.io.click()
        self.assertEqual(f.backend.events, [('mouse_down', 'left'), ('mouse_up', 'left')])

    def test_target_disappearing_between_clicks_prevents_second_down(self):
        f = self.fixture()
        def disappear():
            if f.clock.now >= 50.05:
                f.world.ships = f.world.ships[:1]
        f.clock.callback = disappear
        progress = {}
        with self.assertRaisesRegex(ValueError, 'target no longer observed'):
            f.io.double_click(progress=progress)
        self.assertEqual(progress['completed_clicks'], 1)
        self.assertEqual(f.scope.budget['reserved']['physical_clicks'], 2)
        self.assertEqual(f.raw.held, [])

    def test_scope_revoked_between_clicks_preserves_first_down_and_releases(self):
        f = self.fixture()
        def revoke():
            if f.clock.now >= 50.05:
                f.scope.revoke('stop requested')
        f.clock.callback = revoke
        progress = {}
        with self.assertRaisesRegex(ValueError, 'stop requested'):
            f.io.double_click(progress=progress)
        self.assertEqual(progress['completed_clicks'], 1)
        self.assertEqual(sum(e[0] == 'mouse_down' for e in f.backend.events), 1)
        self.assertEqual(f.scope.budget['reserved']['physical_clicks'], 2)
        self.assertEqual(f.raw.held, [])

    def test_partial_transport_failure_does_not_return_budget(self):
        f = self.fixture()
        f.backend.fail_event = 'mouse_down'
        progress = {}
        with self.assertRaisesRegex(RuntimeError, 'transport failure'):
            f.io.double_click(progress=progress)
        self.assertTrue(progress['transport_outcome_unverified'])
        self.assertEqual(f.scope.budget['reserved']['physical_clicks'], 2)
        self.assertEqual(f.backend.events[-1], ('mouse_up', 'left'))
        self.assertEqual(f.raw.held, [])

    def test_budget_exhaustion_prevents_additional_mouse_down(self):
        f = self.fixture(max_fire_events=1, max_clicks=2)
        f.io.double_click()
        before = list(f.backend.events)
        with self.assertRaisesRegex(ValueError, 'budget exhausted'):
            f.io.click()
        self.assertEqual(f.backend.events, before)
        self.assertEqual(len(f.gate.receipts), 1)

    def test_absolute_or_ctrl_click_never_reaches_main_fire(self):
        for kwargs in ({'position': (200, 100)}, {'ctrl': True}):
            with self.subTest(kwargs=kwargs):
                f = self.fixture()
                with self.assertRaises(ValueError):
                    f.io.click(**kwargs)
                self.assertEqual(f.backend.events, [])
                self.assertEqual(f.scope.budget['reserved']['physical_clicks'], 0)

    def test_safety_override_clears_main_order_and_view(self):
        f = self.fixture(accept=False)
        f.decision['navigation']['foundation_safety_override'] = 'observed torpedo escape'
        f.decision['navigation']['control'] = {'telegraph': 4, 'rudder': 2}
        f.gate.accept(f.decision)
        self.assertIsNone(f.decision['weapon_preparation']['orders'][0]['target_id'])
        self.assertIsNone(f.decision['weapon_preparation']['view_task'])
        self.assertEqual(f.backend.events, [])

    def test_safety_override_cannot_fire_through_scoped_wrapper(self):
        f = self.fixture(accept=False)
        f.decision['navigation']['foundation_safety_override'] = 'observed torpedo escape'
        f.gate.accept(f.decision)
        with self.assertRaises(ValueError):
            f.io.click()
        self.assertEqual(f.backend.events, [])
        self.assertEqual(f.scope.budget['reserved']['physical_clicks'], 0)

    def test_prepress_callback_cannot_revoke_scope_then_insert_mouse_down(self):
        f = self.fixture()
        progress = {}
        with self.assertRaisesRegex(ValueError, 'stop in final validation'):
            f.io.click_with_progress(progress=progress, before_press=lambda: f.scope.revoke('stop in final validation'))
        self.assertEqual(f.backend.events, [])
        self.assertEqual(progress['mouse_downs_confirmed'], 0)
        self.assertEqual(f.scope.budget['reserved']['physical_clicks'], 1)
        self.assertEqual(f.raw.held, [])


if __name__ == '__main__':
    unittest.main()
