from dataclasses import FrozenInstanceError, replace
from types import SimpleNamespace as NS
import unittest

from wows_autopilot.training_scope import BoundedTrainingScope


class TrainingScopeTests(unittest.TestCase):
    def fixture(self, **changes):
        kwargs = dict(capture_id='capture-1', session='session-1', battle_serial=1,
                      build='13699633', own_parameter_id=4074714928, own_entity_id=10,
                      map_name='IDS_SPACES/00_CO_OCEAN', start_monotonic=50,
                      duration_seconds=90, allowed_actions=('camera', 'navigation', 'fire'),
                      fire_modes=('single', 'salvo'), max_navigation_inputs=2,
                      max_fire_events=2, max_clicks=3)
        kwargs.update(changes)
        scope = BoundedTrainingScope(**kwargs)
        world, frame = self.observation()
        proposal = {'status': 'planning_proposal', 'battleId': 'session-1/1',
                    'sourceSequence': 1, 'issuedAt': 100., 'expiresAt': 102.,
                    'execution': {'fireTarget': '20'}, 'tactical': {'side': 1},
                    'integrationVetoes': ['mount_identity_or_yaw_binding_unverified'],
                    'execute': False, 'weaponReleaseAuthorized': False}
        return scope, world, frame, proposal

    def observation(self, seq=1, clock=100., age=0):
        frame = {'schema': 2, 'battle_started': True, 'session': 'session-1',
                 'battle_serial': 1, 'sequence': seq, 'game_clock': clock,
                 'game_version': '15,10,0,13699633',
                 'probe_sampling': {'capture_limits': {'id': 'capture-1'}},
                 'own_ship': {'uiId': 10, 'parameter_binding': {'parameter_id': 4074714928},
                              'alive': 1, 'health': {'health': 76100., 'maxHealth': 76100.}},
                 'components': {'global': {'selfVehicle': [{'entity_id':10,'data':{'weapon_controller':{'selectedWeapon':0}}}],
                                           'battleInfo': [{'data': {
                     'battleType': 'TrainingBattle', 'scenario': 'ST_Test', 'isReplayPlaying': False,
                     'mapName': 'IDS_SPACES/00_CO_OCEAN'}}]}}}
        world = NS(source_session='session-1', battle_serial=1, sequence=seq,
                   game_clock=clock, age_seconds=age, own_id=10, map_name='IDS_SPACES/00_CO_OCEAN',
                   ships=(NS(entity_id=10, own=True, alive=True, hp=76100., max_hp=76100.),))
        return world, frame

    def lease(self, scope, world, frame, proposal):
        return scope.lease(proposal, world, frame, now_game=100., now_monotonic=50.)

    def test_lease_preserves_original_fields_and_unresolved_physical_checks(self):
        scope, world, frame, proposal = self.fixture()
        lease = self.lease(scope, world, frame, proposal)
        self.assertEqual((lease.source_sequence, lease.issued_at, lease.expires_at), (1, 100., 102.))
        self.assertEqual(lease.deadline_monotonic, 51.5)
        self.assertEqual(lease.effective_expires_at, 101.5)
        self.assertEqual(lease.target_id, '20')
        self.assertEqual(lease.integration_vetoes, tuple(proposal['integrationVetoes']))
        self.assertEqual(scope.budget['reserved']['physical_clicks'], 0)
        with self.assertRaises(FrozenInstanceError):
            lease.expires_at = 200

    def test_proposal_can_expire_between_actor_check_and_mouse_tick(self):
        from wows_autopilot.observation_expiry import ObservationExpired
        scope, world, frame, proposal = self.fixture()
        lease = self.lease(scope, world, frame, proposal)
        scope._check_lease(lease,101.5,51.5)
        with self.assertRaises(ObservationExpired):
            scope._check_lease(lease,101.5,51.50001)
        with self.assertRaises(ObservationExpired):
            scope._check_lease(lease,101.50001,51.5)
        with self.assertRaises(ValueError) as invalid:
            scope._check_lease(lease,99.9,50.)
        self.assertNotIsInstance(invalid.exception,ObservationExpired)
        self.assertEqual(scope.budget['reserved']['physical_clicks'],0)

    def test_binding_rejects_other_capture_session_battle_build_and_own_ship(self):
        mutations = [lambda f: f['probe_sampling']['capture_limits'].update(id='other'),
                     lambda f: f.update(session='other'), lambda f: f.update(battle_serial=2),
                     lambda f: f.update(game_version='15,10,0,0'),
                     lambda f: f['own_ship'].update(uiId=99),
                     lambda f: f['own_ship']['parameter_binding'].update(parameter_id=99)]
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                scope, world, frame, _ = self.fixture()
                mutate(frame)
                with self.assertRaisesRegex(ValueError, 'mismatch'):
                    scope.observe(world, frame, now_game=100, now_monotonic=50)

    def test_only_active_live_armor_training_on_bound_map_is_accepted(self):
        variants = [('battleType', 'RandomBattle'), ('scenario', 'domination'),
                    ('isReplayPlaying', True), ('mapName', 'another_map')]
        for key, value in variants:
            with self.subTest(key=key):
                scope, world, frame, _ = self.fixture()
                frame['components']['global']['battleInfo'][0]['data'][key] = value
                with self.assertRaisesRegex(ValueError, 'training/map'):
                    scope.observe(world, frame, now_game=100, now_monotonic=50)
        scope, world, frame, _ = self.fixture()
        frame['battle_started'] = False
        with self.assertRaises(ValueError):
            scope.observe(world, frame, now_game=100, now_monotonic=50)

    def test_world_and_frame_cannot_come_from_different_observations(self):
        scope, world, frame, _ = self.fixture()
        world.sequence = 2
        with self.assertRaisesRegex(ValueError, 'world/frame'):
            scope.observe(world, frame, now_game=100, now_monotonic=50)

    def test_dead_missing_or_contradictory_own_health_blocks_input(self):
        mutations = [lambda w, f: f['own_ship'].update(alive=0),
                     lambda w, f: f['own_ship']['health'].update(health=0),
                     lambda w, f: f['own_ship'].update(health=None),
                     lambda w, f: setattr(w.ships[0], 'alive', False),
                     lambda w, f: setattr(w.ships[0], 'hp', 50000.),
                     lambda w, f: setattr(w, 'ships', ())]
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                scope, world, frame, proposal = self.fixture()
                lease = self.lease(scope, world, frame, proposal)
                mutate(world, frame)
                with self.assertRaises(ValueError):
                    scope.check(lease, world, frame, action='camera', now_game=100, now_monotonic=50)

    def test_source_freshness_rejects_old_future_and_nonfinite_times(self):
        for game in (99.99, 100.751, float('nan')):
            with self.subTest(game=game):
                scope, world, frame, _ = self.fixture()
                with self.assertRaises(ValueError):
                    scope.observe(world, frame, now_game=game, now_monotonic=50)
        scope, world, frame, _ = self.fixture()
        world.age_seconds = .8
        with self.assertRaises(ValueError):
            scope.observe(world, frame, now_game=100, now_monotonic=50)

    def test_frozen_game_clock_cannot_keep_same_frame_fresh(self):
        scope, world, frame, proposal = self.fixture()
        lease = self.lease(scope, world, frame, proposal)
        with self.assertRaisesRegex(ValueError, 'monotonic clock'):
            scope.check(lease, world, frame, action='camera', now_game=100, now_monotonic=50.8)

    def test_monotonic_clock_cannot_move_backwards(self):
        scope, world, frame, proposal = self.fixture()
        lease = self.lease(scope, world, frame, proposal)
        scope.check(lease, world, frame, action='camera', now_game=100.1, now_monotonic=50.1)
        with self.assertRaisesRegex(ValueError, 'monotonic deadline or order'):
            scope.check(lease, world, frame, action='camera', now_game=100.1, now_monotonic=50.05)

    def test_scope_deadline_and_revocation_survive_fresh_sources(self):
        scope, world, frame, proposal = self.fixture(duration_seconds=1)
        lease = self.lease(scope, world, frame, proposal)
        newer, newer_frame = self.observation(2, 101.1)
        with self.assertRaisesRegex(ValueError, 'deadline'):
            scope.check(lease, newer, newer_frame, action='camera', now_game=101.1, now_monotonic=51.1)
        scope, world, frame, proposal = self.fixture()
        lease = self.lease(scope, world, frame, proposal)
        scope.revoke('user stop')
        with self.assertRaisesRegex(ValueError, 'user stop'):
            scope.check(lease, world, frame, action='camera', now_game=100, now_monotonic=50)

    def test_cached_proposal_keeps_original_expiry_with_new_world(self):
        scope, world, frame, proposal = self.fixture()
        lease = self.lease(scope, world, frame, proposal)
        newer, newer_frame = self.observation(2, 101.)
        reused = scope.lease(proposal, newer, newer_frame, now_game=101, now_monotonic=51)
        self.assertIs(reused, lease)
        self.assertEqual(reused.source_sequence, 1)
        newest, newest_frame = self.observation(3, 101.6)
        with self.assertRaisesRegex(ValueError, 'original foundation proposal expired'):
            scope.lease(proposal, newest, newest_frame, now_game=101.6, now_monotonic=51.6)

    def test_newer_source_cannot_extend_short_original_proposal_expiry(self):
        scope, world, frame, proposal = self.fixture()
        proposal['expiresAt'] = 100.4
        lease = self.lease(scope, world, frame, proposal)
        newer, newer_frame = self.observation(2, 100.5)
        with self.assertRaisesRegex(ValueError, 'original foundation proposal expired'):
            scope.check(lease, newer, newer_frame, action='camera', now_game=100.5, now_monotonic=50.5)

    def test_cached_proposal_cannot_change_expiry_target_or_sector(self):
        mutations = [lambda p: p.update(expiresAt=101.9),
                     lambda p: p['execution'].update(fireTarget='21'),
                     lambda p: p['tactical'].update(side=-1)]
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                scope, world, frame, proposal = self.fixture()
                self.lease(scope, world, frame, proposal)
                mutate(proposal)
                with self.assertRaisesRegex(ValueError, 'mutated or renewed'):
                    self.lease(scope, world, frame, proposal)

    def test_unobserved_old_proposal_source_is_not_invented(self):
        scope, _, _, proposal = self.fixture()
        newer, newer_frame = self.observation(2, 100.5)
        with self.assertRaisesRegex(ValueError, 'source was not observed'):
            scope.lease(proposal, newer, newer_frame, now_game=100.5, now_monotonic=50.5)

    def test_retained_planner_source_can_be_consumed_after_new_observation(self):
        scope, world, frame, proposal = self.fixture()
        scope.observe(world, frame, now_game=100, now_monotonic=50)
        newer, newer_frame = self.observation(2, 100.5)
        lease = scope.lease(proposal, newer, newer_frame, now_game=100.5, now_monotonic=50.5)
        self.assertEqual(lease.source_sequence, 1)
        self.assertEqual(lease.deadline_monotonic, 51.5)

    def test_foreign_or_copied_lease_cannot_authorize_input(self):
        scope, world, frame, proposal = self.fixture()
        lease = self.lease(scope, world, frame, proposal)
        other, other_world, other_frame, other_proposal = self.fixture()
        self.lease(other, other_world, other_frame, other_proposal)
        for owner, attempted in ((other, lease), (scope, replace(lease))):
            with self.assertRaisesRegex(ValueError, 'does not belong'):
                owner.check(attempted, world, frame, action='camera', now_game=100, now_monotonic=50)

    def test_source_regression_and_same_sequence_clock_mutation_fail(self):
        scope, world, frame, proposal = self.fixture()
        self.lease(scope, world, frame, proposal)
        changed, changed_frame = self.observation(1, 100.1)
        with self.assertRaisesRegex(ValueError, 'changed game clock'):
            scope.observe(changed, changed_frame, now_game=100.1, now_monotonic=50.1)
        newer, newer_frame = self.observation(2, 100.5)
        scope.observe(newer, newer_frame, now_game=100.5, now_monotonic=50.5)
        with self.assertRaisesRegex(ValueError, 'regressed'):
            scope.observe(world, frame, now_game=100.5, now_monotonic=50.5)

    def test_navigation_budget_is_reserved_before_io_and_not_refunded(self):
        scope, world, frame, proposal = self.fixture(max_navigation_inputs=1)
        lease = self.lease(scope, world, frame, proposal)
        receipt = scope.reserve('nav-1', lease, world, frame, action='navigation', now_game=100, now_monotonic=50)
        self.assertFalse(receipt['input_confirmed'])
        self.assertEqual(scope.budget['reserved']['navigation_inputs'], 1)
        # Even if no input follows, the attempt consumes its budget.
        with self.assertRaisesRegex(ValueError, 'budget exhausted'):
            scope.reserve('nav-2', lease, world, frame, action='navigation', now_game=100, now_monotonic=50)

    def test_salvo_consumes_two_clicks_even_when_only_first_was_inserted(self):
        scope, world, frame, proposal = self.fixture()
        lease = self.lease(scope, world, frame, proposal)
        receipt = scope.reserve('salvo-1', lease, world, frame, action='fire', fire_mode='salvo', now_game=100, now_monotonic=50)
        self.assertEqual(receipt['charged']['physical_clicks'], 2)
        # A backend might fail after its first click. There is no refund API.
        with self.assertRaisesRegex(ValueError, 'budget exhausted'):
            scope.reserve('salvo-2', lease, world, frame, action='fire', fire_mode='salvo', now_game=100, now_monotonic=50)
        scope.reserve('single-2', lease, world, frame, action='fire', fire_mode='single', now_game=100, now_monotonic=50)
        self.assertEqual(scope.budget['reserved'], {'navigation_inputs': 0, 'fire_events': 2, 'physical_clicks': 3, 'secondary_locks': 0})
        # Per-mousedown revalidation remains possible after a full reservation.
        scope.check(lease, world, frame, action='fire', fire_mode='single', now_game=100, now_monotonic=50)

    def test_duplicate_request_does_not_retry_or_charge_again(self):
        scope, world, frame, proposal = self.fixture()
        lease = self.lease(scope, world, frame, proposal)
        scope.reserve('one', lease, world, frame, action='navigation', now_game=100, now_monotonic=50)
        before = scope.budget
        with self.assertRaisesRegex(ValueError, 'unique training input'):
            scope.reserve('one', lease, world, frame, action='navigation', now_game=100, now_monotonic=50)
        self.assertEqual(scope.budget, before)

    def test_event_limit_and_physical_limit_are_independent(self):
        scope, world, frame, proposal = self.fixture(max_fire_events=1, max_clicks=8)
        lease = self.lease(scope, world, frame, proposal)
        scope.reserve('one', lease, world, frame, action='fire', fire_mode='single', now_game=100, now_monotonic=50)
        with self.assertRaisesRegex(ValueError, 'budget exhausted'):
            scope.reserve('two', lease, world, frame, action='fire', fire_mode='single', now_game=100, now_monotonic=50)

    def test_camera_scope_does_not_implicitly_allow_navigation_or_firing(self):
        scope, world, frame, proposal = self.fixture(allowed_actions=('camera',), fire_modes=(),
                                                    max_navigation_inputs=0, max_fire_events=0, max_clicks=0)
        lease = self.lease(scope, world, frame, proposal)
        scope.check(lease, world, frame, action='camera', now_game=100, now_monotonic=50)
        for action in ('navigation', 'fire', 'ammunition', 'secondary_lock'):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, 'action outside'):
                scope.check(lease, world, frame, action=action, now_game=100, now_monotonic=50)

    def test_single_permission_cannot_enable_salvo_or_fire_without_target(self):
        scope, world, frame, proposal = self.fixture(fire_modes=('single',))
        lease = self.lease(scope, world, frame, proposal)
        scope.check(lease, world, frame, action='navigation', now_game=100, now_monotonic=50)
        with self.assertRaisesRegex(ValueError, 'fire mode outside'):
            scope.check(lease, world, frame, action='fire', fire_mode='salvo', now_game=100, now_monotonic=50)
        scope, world, frame, proposal = self.fixture()
        proposal['execution']['fireTarget'] = None
        lease = self.lease(scope, world, frame, proposal)
        with self.assertRaisesRegex(ValueError, 'main-fire hold'):
            scope.reserve('fire', lease, world, frame, action='fire', fire_mode='single', now_game=100, now_monotonic=50)

    def test_budget_snapshot_cannot_edit_live_budget(self):
        scope, _, _, _ = self.fixture()
        exposed = scope.budget
        exposed['reserved']['physical_clicks'] = -99
        exposed['limits']['physical_clicks'] = 1000
        self.assertEqual(scope.budget['reserved']['physical_clicks'], 0)
        self.assertEqual(scope.budget['limits']['physical_clicks'], 3)

    def test_unbounded_or_inconsistent_scope_is_rejected(self):
        changes = [dict(duration_seconds=181), dict(max_clicks=9), dict(max_navigation_inputs=True),
                   dict(max_proposal_age=3), dict(max_source_age=2), dict(fire_modes=('automatic',)),
                   dict(allowed_actions=('camera',)), dict(max_navigation_inputs=0)]
        for change in changes:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.fixture(**change)


if __name__ == '__main__':
    unittest.main()
