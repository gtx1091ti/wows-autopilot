import copy
import unittest
from types import SimpleNamespace as NS
from tests.test_windows_input import FakeBackend, Clock
from wows_autopilot.windows_input import BoundedInput
from wows_autopilot.main_weapon_executor import MainWeaponExecutor
from wows_autopilot.fire_freshness import ShotFreshness


class DecisionStub:
    """Geometry is covered by core tests; these fixtures exercise input timing."""
    def make_lead(self, prepared, flight, final=False, aim_part='upper_belt',reselect=False):
        return dict(prepared['lead'], observed_at=prepared['motion']['observed_at'],
                    flight_time_s=flight, final=final, aim_part=aim_part)

    def project_solution(self, prepared, lead, now):
        return dict(prepared, lead=lead)

    def check_release(self, prepared, world, frame, flight, now, **timing):
        self.last_observed_flight = flight
        return {'conditions': {'trajectory': timing['trajectory_complete'],
                'settled': timing['settled_seconds'] >= .12,
                'final_observed': now-timing['final_started_at'] >= .15,
                'fresh_flight_time': abs(flight-prepared['lead']['flight_time_s']) <= .15},
                'hoop_ray_error_ui_pixels': 0., 'motion_offset_change_game_m': 0.}

    def freshness(self, prepared, world, anchor_game, anchor_monotonic):
        return ShotFreshness(anchor_game, anchor_monotonic, world.game_clock,
            prepared['measurement']['read_started_game_clock'], prepared['motion']['observed_at'],
            prepared['lead']['observed_at'])


class MainWeaponExecutorTests(unittest.TestCase):
    def setUp(self):
        self.clock, self.backend, self.core = Clock(), FakeBackend(), DecisionStub()
        self.io = BoundedInput(self.backend, lambda: self.clock.now, self.clock.sleep)
        self.actor = MainWeaponExecutor(self.core, max_shots=2, clock=lambda: self.clock.now)

    def observe(self, sequence, error=(0., 0.), flight=5., allow_final=True, ready=True, motion_kind=None):
        now = 100+self.clock.now
        lead = self.actor.synchronize(('s', 1, 7), now) or {
            'context': ('s', 1), 'target_id': 7, 'observed_at': now,
            'flight_time_s': flight, 'final': False, 'aim_part': 'upper_belt'}
        p = {'context': ('s', 1), 'target_id': 7, 'state': 'structured_aim_ready',
             'motion': {'history_span_s': 5., 'observed_at': now, 'model_kind':motion_kind}, 'lead': lead,
             'flight_time_game_s': flight, 'measurement': {'observed_game_clock': now, 'read_started_game_clock': now},
             'error_ui_pixels': error}
        self.world = NS(source_session='s', battle_serial=1, sequence=sequence, game_clock=now,
                        ships=[NS(entity_id=7, hp=1000.)])
        self.frame = {'session': 's', 'battle_serial': 1, 'sequence': sequence,
                      'ribbon_capture': {'registered': True, 'events': []}}
        self.ui = {'ready_ui_gun_ids': [0] if ready else [], 'ui_ready_and_aimed_gun_ids': [0] if ready else []}
        return self.actor.observe(p, self.world, self.frame, self.ui, sequence, now,
            anchor_game=now, anchor_monotonic=self.clock.now, allow_final=allow_final)

    def test_precision_trims_keep_the_original_envelope_for_larger_moves(self):
        curve=self.actor.cadence.trajectory
        ordinary=[curve.duration_for(d) for d in (4.,15.,80.,720.)]
        curve.main_timing(calibrated_close=False,tracking=True)
        self.assertLess(curve.duration_for(4.),ordinary[0])
        self.assertGreaterEqual(curve.duration_for(4.)**2,5.78*4./8300.-1.e-9)
        self.assertEqual([curve.duration_for(d) for d in (15.,80.,720.)],ordinary[1:])
        curve.main_timing(calibrated_close=True,tracking=True)
        self.assertEqual(curve.duration_for(4.),.12)

    def test_same_projection_hoop_residual_can_drive_a_small_correction(self):
        from wows_autopilot.main_weapon_executor import camera_residual
        # Marceau withdrawal 3, 7990.137. Only the hoop gate was false.
        p=dict(error_ui_pixels=(-2.89,-.36),ray_error_ui=(-3.38,-.06))
        self.assertEqual(camera_residual(p,3.2),p['ray_error_ui'])
        self.assertEqual(p['error_ui_pixels'],(-2.89,-.36))
        for ray in (None,(-2.,-.06),(-3.1,0.),(20.,3.),(0.,-90.)):
            self.assertEqual(camera_residual(dict(p,ray_error_ui=ray),3.2),p['error_ui_pixels'])

    def test_continuous_reload_tracks_the_moving_point_until_ready(self):
        self.actor.reload_placement_window=True
        self.clock.now=.2
        self.observe(1, ready=False, motion_kind='contact_trajectory')
        self.assertIsNone(self.actor.pending)
        self.clock.now=.4
        self.observe(2, error=(17.,0.), ready=False, motion_kind='contact_trajectory')
        self.assertIsNone(self.actor.pending)
        self.assertIsNone(self.actor.candidate)
        self.clock.now=.5
        self.observe(3, ready=True, motion_kind='contact_trajectory')
        self.assertEqual(self.actor.pending['lead']['observed_at'],100.5)
        self.assertEqual([], self.backend.events)

    def test_preload_placement_can_be_released_on_first_ready_observation(self):
        self.clock.now=.2
        self.actor.reload_placement_window=True
        self.observe(1,ready=False)
        self.assertIsNotNone(self.actor.pending)
        self.assertIsNone(self.actor.candidate)
        self.clock.now=.4
        self.observe(2,ready=False)
        self.assertIsNone(self.actor.candidate)
        self.clock.now=.45
        self.actor.reload_placement_window=False
        self.observe(3)
        self.assertIsNotNone(self.actor.candidate)

    def candidate(self):
        self.clock.now = .2
        self.observe(1)
        self.clock.now = .4
        self.observe(2)
        self.assertIsNotNone(self.actor.candidate)

    def test_first_observation_after_stroke_can_plan_while_release_still_waits(self):
        self.clock.now=.25
        self.actor.last_input=.24
        self.observe(1)
        self.assertIsNotNone(self.actor.pending)
        self.assertIsNone(self.actor.candidate)
        self.assertEqual(self.backend.events,[])
        self.clock.now=.45
        self.observe(2)
        self.assertIsNotNone(self.actor.candidate)

    def test_matching_final_point_preserves_moving_stroke_and_waits_for_settle(self):
        self.observe(1,error=(100.,0.),allow_final=False)
        stroke=self.actor.cadence.trajectory.key
        self.clock.sleep(.05)
        self.observe(2,error=(90.,0.))
        self.assertTrue(self.actor.moving)
        self.assertTrue(self.actor.pending['lead']['final'])
        self.assertEqual(self.actor.cadence.trajectory.key,stroke)
        self.assertIsNone(self.actor.candidate)

    def test_many_smooth_packets_follow_one_decision_without_frame_waits(self):
        self.observe(1, error=(200., 80.), allow_final=False)
        for _ in range(50):
            self.clock.sleep(.01)
            self.actor.tick(self.io)
        packets = [e for e in self.backend.events if e[0] == 'move_relative']
        self.assertGreater(len(packets), 15)
        self.assertLessEqual(max(abs(v) for e in packets for v in e[1:]), 80)
        self.assertEqual(len(self.actor.cadence.decision_times), 1)
        self.assertEqual(self.actor.cadence.state, 'holding')

    def test_observation_loss_stops_continuous_trajectory(self):
        self.observe(1, error=(1000., 500.), allow_final=False)
        self.clock.sleep(.1)
        self.actor.tick(self.io)
        count = len(self.backend.events)
        self.clock.sleep(.8)
        self.actor.tick(self.io)
        self.assertEqual(len(self.backend.events), count)
        self.assertFalse(self.actor.stopped)
        self.assertFalse(self.actor.moving)
        self.observe(2,error=(100.,20.),allow_final=False)
        self.clock.sleep(.05)
        self.actor.tick(self.io)
        self.assertGreater(len(self.backend.events),count)

    def test_expired_global_lease_stops_ticks_without_repeated_events(self):
        self.observe(1, error=(1000., 500.), allow_final=False)
        self.actor.lease_expires_monotonic = .05
        self.clock.sleep(.06)
        self.actor.tick(self.io)
        count = len(self.actor.drain_events())
        self.assertGreater(count, 0)
        for _ in range(10):
            self.clock.sleep(.01)
            self.actor.tick(self.io)
        self.assertEqual(self.backend.events, [])
        self.assertEqual(self.actor.drain_events(), [])

    def test_timely_commit_is_one_use_and_updates_outcome(self):
        self.candidate()
        reservations = []
        shot = self.actor.commit(self.io, lambda s: reservations.append(s['number']))
        self.assertEqual(reservations, [1])
        self.assertTrue(shot['input_inserted'])
        with self.assertRaisesRegex(ValueError, 'candidate'):
            self.actor.commit(self.io, lambda _: self.fail('duplicate reservation'))
        self.world.sequence = 3; self.world.game_clock = shot['input_game_clock']+8.1
        self.world.ships[0].hp = 850
        self.frame['sequence'] = 3
        self.frame['ribbon_capture']['events'] = [{'sequence': 1, 'ribbon_id': 15,
                                                   'game_clock': shot['input_game_clock']+5}]
        self.actor.observe_frame(self.world, self.frame, {'ready_ui_gun_ids': []}, self.world.game_clock)
        self.assertEqual(shot['observed_hp_loss'], 150)
        self.assertEqual(shot['feedback_observed_game_clock'],self.world.game_clock)
        self.assertEqual(shot['feedback_source_frame'],3)
        self.assertTrue(shot['reload_transition_observed'])
        self.assertIsNone(self.actor.active_shot)

    def test_navigation_revokes_final_but_preserves_continuous_stroke_and_target(self):
        self.clock.now=.2
        self.observe(1,error=(200.,80.))
        self.assertIsNotNone(self.actor.pending);self.assertTrue(self.actor.moving)
        key=self.actor.cadence.key;trajectory=self.actor.cadence.trajectory
        decisions=list(self.actor.cadence.decision_times);context=self.actor.context
        original_lead=copy.deepcopy(self.actor.pending['lead'])
        self.clock.sleep(.03);self.actor.on_navigation_input()
        self.assertEqual(self.actor.pending['lead'],original_lead);self.assertIsNone(self.actor.candidate)
        self.assertIs(self.actor.cadence.trajectory,trajectory);self.assertEqual(self.actor.cadence.key,key)
        self.assertEqual(self.actor.context,context);self.assertFalse(self.actor.stopped)
        self.clock.sleep(.01);self.actor.tick(self.io)
        self.assertTrue(any(e[0]=='move_relative' for e in self.backend.events))
        self.observe(2,error=(180.,70.))
        self.assertEqual(self.actor.cadence.key,key)
        self.assertEqual(self.actor.cadence.decision_times,decisions)
        self.assertIsNotNone(self.actor.pending);self.assertIsNone(self.actor.candidate)
        with self.assertRaisesRegex(ValueError,'candidate'):
            self.actor.commit(self.io,lambda _:self.fail('navigation-revoked shot reserved'))

    def test_navigation_does_not_restore_operator_stopped_actor(self):
        self.actor.stop();self.actor.on_navigation_input()
        self.assertTrue(self.actor.stopped);self.assertIsNone(self.actor.tick(self.io))
        self.assertEqual(self.backend.events,[])

    def test_projection_at_helm_completion_cannot_seed_a_new_final(self):
        self.clock.now=.2
        self.actor.on_navigation_input()
        self.observe(1)
        self.assertIsNone(self.actor.pending)
        self.clock.sleep(.08);self.observe(2)
        self.assertIsNotNone(self.actor.pending)
        self.assertIsNone(self.actor.candidate)

    def test_helm_change_rechecks_existing_lead_without_resetting_its_age(self):
        self.candidate()
        lead=copy.deepcopy(self.actor.pending['lead'])
        self.actor.on_navigation_input()
        self.observe(3)
        self.assertIsNone(self.actor.candidate)
        self.assertIn('post_helm_projection',self.actor.waiting_reason)
        self.clock.sleep(.2);self.observe(4)
        self.assertIsNotNone(self.actor.candidate)
        self.assertEqual(self.actor.candidate['lead'],lead)

    def test_short_order_gap_preserves_only_original_lead_until_new_observation(self):
        self.candidate()
        prior=copy.deepcopy(self.actor.pending['lead'])
        self.actor.pause_for_order_refresh()
        self.assertIsNone(self.actor.candidate)
        self.assertFalse(self.actor.moving)
        self.assertEqual(self.actor.synchronize(('s',1,7),100.45),prior)
        self.clock.now=.45
        self.observe(3)
        self.assertIsNotNone(self.actor.candidate)
        self.actor.pause_for_order_refresh()
        self.assertIsNone(self.actor.synchronize(('s',1,7),102.))
        self.assertIsNone(self.actor.candidate)

    def test_slow_reservation_cannot_insert_expired_click(self):
        self.candidate()
        shot=self.actor.commit(self.io, lambda _: self.clock.sleep(.2))
        self.assertFalse(any(e[0] == 'mouse_down' for e in self.backend.events))
        self.assertEqual(len(self.actor.shots), 1)
        self.assertFalse(self.actor.shots[0]['input_inserted'])
        self.assertFalse(self.actor.stopped);self.assertFalse(self.io.cancel.is_set())
        self.assertIn('expired',shot['input_deferral_reason'])

    def test_target_change_and_interrupt_revoke_pending_fire(self):
        self.candidate()
        self.actor.synchronize(('s', 1, 8), 100+self.clock.now)
        self.assertIsNone(self.actor.pending)
        self.assertIsNone(self.actor.candidate)
        with self.assertRaises(ValueError):
            self.actor.commit(self.io, lambda _: self.fail('old target reserved'))
        self.actor.interrupt('secondary camera request')
        self.assertFalse(self.actor.moving)

    def test_navigation_sequence_defers_final_but_keeps_rolling_preaim(self):
        self.observe(1,error=(200.,20.),allow_final=False)
        key=self.actor.cadence.key
        self.actor.interrupt('navigation input')
        self.assertTrue(self.actor.moving)
        self.assertEqual(self.actor.cadence.key,key)
        self.clock.sleep(.1);self.actor.tick(self.io)
        self.assertTrue(self.backend.events)
        # Once a final placement exists it is revoked immediately; subsequent
        # rudder inputs extend the quiet interval without spawning new finals.
        self.actor.cadence.halt();self.clock.now=1.
        self.observe(2);self.assertIsNotNone(self.actor.pending)
        for n in range(3):
            self.actor.interrupt('navigation input')
            self.assertIsNone(self.actor.pending)
            self.clock.sleep(.5);self.observe(3+n)
            self.assertIsNone(self.actor.pending)
            self.assertIsNone(self.actor.candidate)
        self.clock.sleep(.16);self.observe(6)
        self.assertIsNotNone(self.actor.pending)

    def test_observed_lock_loss_cancels_stroke_without_waiting_for_watchdog(self):
        self.observe(1, error=(1000., 500.), allow_final=False)
        self.actor.observe({'context': ('s', 1), 'target_id': 7, 'state': 'waiting_for_matching_lock'},
            self.world, self.frame, self.ui, 2, 100., anchor_game=100., anchor_monotonic=0.)
        self.clock.sleep(.01)
        self.actor.tick(self.io)
        self.assertFalse(self.actor.moving)
        self.assertEqual(self.backend.events, [])

    def test_brief_aligned_final_does_not_wait_for_stale_preaim_stroke(self):
        self.clock.now=.2
        self.observe(1,error=(240.,0.),flight=.62,ready=False)
        self.assertTrue(self.actor.moving)
        self.core.project_solution=lambda p,lead,now:dict(p,lead=lead,error_ui_pixels=(0.,0.))
        self.clock.now=.3
        self.observe(2,error=(70.,0.),flight=.62)
        self.assertFalse(self.actor.moving)
        self.assertIsNotNone(self.actor.pending)
        # The fixture's independent post-plan check still applies.
        self.assertIsNone(self.actor.candidate)
        self.clock.now=.46
        self.observe(3,flight=.62)
        self.assertIsNotNone(self.actor.candidate)
        self.assertFalse(self.backend.events)

    def test_midrange_motion_mismatch_disposes_only_the_disproved_point(self):
        self.clock.now=.2
        self.observe(1,flight=5.64)
        self.assertIsNotNone(self.actor.pending)
        self.actor.waiting_reason=['motion_consistent','aim_error']
        self.assertIsNone(self.actor.synchronize(('s',1,7),100.32))
        self.assertIsNone(self.actor.candidate)
        self.clock.now=.33
        self.observe(2,flight=5.64)
        self.assertAlmostEqual(self.actor.pending['at'],100.33)
        self.assertIsNone(self.actor.candidate)

    def test_brief_disproved_point_is_refreshed_without_waiting_a_full_second(self):
        self.clock.now=.2
        self.observe(1,flight=.91)
        self.clock.now=.38
        self.observe(2,flight=.60)
        self.assertIn('fresh_flight_time',self.actor.waiting_reason)
        self.assertIsNone(self.actor.candidate)
        self.clock.now=.48
        self.observe(3,flight=.60)
        self.assertAlmostEqual(self.actor.pending['lead']['flight_time_s'],.60)
        self.assertIsNone(self.actor.candidate)
        self.clock.now=.65
        self.observe(4,flight=.60)
        self.assertIsNotNone(self.actor.candidate)
        self.assertFalse(self.backend.events)

    def test_current_flight_is_checked_against_frozen_flight(self):
        self.candidate()
        frozen = copy.deepcopy(self.actor.pending['lead'])
        self.clock.sleep(.05)
        self.observe(3, flight=6.)
        self.assertEqual(self.actor.pending['lead'], frozen)
        self.assertEqual(self.core.last_observed_flight, 6.)
        self.assertIsNone(self.actor.candidate)
        self.assertIn('fresh_flight_time', self.actor.waiting_reason)

    def test_disproved_long_flight_replans_on_the_next_fresh_projection(self):
        self.clock.now=.2
        self.observe(1,flight=7.26)
        self.clock.now=.36
        self.observe(2,flight=7.01)
        self.assertIn('fresh_flight_time',self.actor.waiting_reason)
        self.assertIsNone(self.actor.candidate)
        self.clock.now=.42
        self.observe(3,flight=7.02)
        self.assertAlmostEqual(self.actor.pending['lead']['flight_time_s'],7.02)
        self.assertFalse(self.backend.events)

    def test_global_order_can_expire_while_local_observation_is_still_fresh(self):
        self.candidate()
        self.actor.candidate['release_deadline_game_clock'] = 100+self.clock.now+.02
        shot=self.actor.commit(self.io, lambda _: self.clock.sleep(.03))
        self.assertFalse(any(e[0] == 'mouse_down' for e in self.backend.events))
        self.assertIn('global main order expired',shot['input_deferral_reason'])
        self.assertFalse(self.actor.stopped)

    def test_cancelled_final_window_does_not_leave_click_candidate(self):
        self.candidate()
        self.clock.sleep(.05)
        p = self.observe(3, allow_final=False)
        self.assertFalse(p['lead']['final'])
        self.assertIsNone(self.actor.pending)
        self.assertIsNone(self.actor.candidate)

    def test_zero_allowance_can_align_but_cannot_fire(self):
        self.actor.max_shots = 0
        self.candidate()
        with self.assertRaisesRegex(ValueError, 'allowance'):
            self.actor.commit(self.io, lambda _: self.fail('unallowed shot reserved'))
        self.assertEqual(self.backend.events, [])

    def test_feedback_stays_bound_to_fired_target_after_view_switch(self):
        self.candidate()
        shot = self.actor.commit(self.io, lambda _: None)
        self.actor.synchronize(('s', 1, 8), 100+self.clock.now)
        self.world.ships = [NS(entity_id=7, hp=900.), NS(entity_id=8, hp=50.)]
        self.world.sequence = self.frame['sequence'] = 3
        self.world.game_clock = shot['input_game_clock']+8.1
        self.actor.observe_frame(self.world, self.frame, self.ui, self.world.game_clock)
        self.assertEqual(shot['observed_hp_loss'], 100.)

    def test_missing_target_feedback_is_marked_incomplete(self):
        self.candidate()
        shot = self.actor.commit(self.io, lambda _: None)
        self.world.ships = []
        self.world.sequence = self.frame['sequence'] = 3
        self.world.game_clock = shot['input_game_clock']+8.1
        self.actor.observe_frame(self.world, self.frame, self.ui, self.world.game_clock)
        self.assertTrue(shot['hp_observation_incomplete'])

    def test_combat_loop_ticks_main_without_consuming_world_frame(self):
        from wows_autopilot.combat_loop import CombatLoop
        # This narrow fixture exercises the public dispatch path only; tactical
        # construction and global state are covered in test_combat_loop.
        loop = object.__new__(CombatLoop)
        loop.main_executor = self.actor
        loop.executed_frame = ('s', 1, 1)
        self.observe(1, error=(150., 80.), allow_final=False)
        for _ in range(35):
            self.clock.sleep(.01)
            loop.tick_main(self.io, self.clock.now)
        self.assertGreater(len(self.backend.events), 10)
        self.assertEqual(loop.executed_frame, ('s', 1, 1))

    def test_combat_loop_stale_global_target_lease_revokes_fire(self):
        from wows_autopilot.combat_loop import CombatLoop
        from unittest.mock import patch
        self.candidate()
        loop = object.__new__(CombatLoop)
        loop.main_executor = self.actor
        loop.weapons = NS(ui_schema={})
        decision = {'state': 'engage', 'world': NS(source_session='s', battle_serial=1,
                    game_clock=self.world.game_clock-2),
                    'weapon_preparation': {'view_task': {'weapon': 'main', 'target_id': 7}}}
        with patch('wows_autopilot.combat_loop.decode_main_ui', return_value=self.ui):
            result = loop.refresh_main(decision, self.world, self.frame, None, self.world.game_clock,
                                       anchor_game=self.world.game_clock, anchor_monotonic=self.clock.now)
        self.assertEqual(result['state'], 'waiting_for_global_main_order')
        self.assertIsNone(self.actor.candidate)
        self.assertIsNone(self.actor.pending)


if __name__ == '__main__':
    unittest.main()
