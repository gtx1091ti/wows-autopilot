"""Early motion may place the camera; only full history may prepare a shot."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace as NS
import unittest

from tests import test_structured_main_aim as aim_fixtures
from wows_autopilot.main_weapon_executor import MainWeaponExecutor
from wows_autopilot.structured_target_motion import StructuredTargetMotion, displacement, SPEED_SCALE


ROOT = Path(__file__).resolve().parents[1]


class InitialMotionTests(unittest.TestCase):
    def feed(self, track, times, *, velocity=(.03, .04), acceleration=0., target=7,
             context=('battle', 1), start_sequence=0, heading_rate=0.):
        for i, t in enumerate(times, start_sequence):
            position = [velocity[0]*t, velocity[1]*t+.5*acceleration*t*t]
            track.update({'observed_game_clock': t, 'position_native': [position[0]/.03, 0., position[1]/.03],
                          'target_ui_id': target}, heading_rate*t, context=context, sequence=i, native_unit_km=.03)

    def test_brief_projection_fit_requires_fresh_continuous_qualified_measurements(self):
        from wows_autopilot.structured_target_motion import final_history_ready
        track=StructuredTargetMotion(35,high_rate=True,rolling_only=True)
        self.feed(track,[.125*i for i in range(7)])
        self.assertIsNone(track.brief_projection_fit(.75,.9))
        self.assertIsNone(track.brief_projection_fit(.75,1.5))
        self.assertIsNone(track.brief_projection_fit(1.,.6))
        fit=track.brief_projection_fit(.75,.62)
        self.assertTrue(final_history_ready(fit,.62))
        self.assertFalse(final_history_ready(fit,1.1))
        self.assertFalse(fit['weapon_release_authorized'])
        self.assertAlmostEqual(displacement(fit,.62,final=True)[0],.03*.62)
        self.assertIsNone(track.estimate(.75))
        with self.assertRaises(ValueError):displacement(fit,2.,final=True)

    def test_brief_projection_fit_rejects_gaps_and_inconsistent_velocity(self):
        track=StructuredTargetMotion(35,high_rate=True,rolling_only=True)
        self.feed(track,[0.,.12,.24,.65,.78,.9])
        self.assertIsNone(track.brief_projection_fit(.9,.6))
        track=StructuredTargetMotion(35,high_rate=True,rolling_only=True)
        self.feed(track,[.125*i for i in range(7)],acceleration=.02)
        self.assertIsNone(track.brief_projection_fit(.75,.62))

    def test_short_baseline_provides_velocity_without_weakening_default_estimate(self):
        track = StructuredTargetMotion(35)
        self.feed(track, (0., .2, .4))
        self.assertIsNone(track.estimate(.4))
        state = track.estimate(.4, allow_preaim=True)
        self.assertEqual(state['model_kind'], 'short_window_constant_velocity')
        self.assertEqual(state['history_qualification']['sample_count'], 3)
        self.assertAlmostEqual(state['velocity_km_s'][0], .03)
        self.assertAlmostEqual(state['velocity_km_s'][1], .04)
        self.assertEqual(state['net_longitudinal_acceleration_km_s2'], 0.)
        self.assertFalse(state['acceleration_evidence']['acceleration_supported'])
        self.assertFalse(state['final_fire_eligible'])
        self.assertFalse(state['weapon_release_authorized'])
        self.assertAlmostEqual(displacement(state, 5.)[0], .15)

    def test_two_points_or_too_short_a_span_cannot_seed_preaim(self):
        for times in ((0., .4), (0., .1, .2, .3)):
            with self.subTest(times=times):
                track = StructuredTargetMotion(35)
                self.feed(track, times)
                self.assertIsNone(track.estimate(times[-1], allow_preaim=True))

    def test_float_roundoff_does_not_add_an_extra_sample_interval(self):
        track = StructuredTargetMotion(35)
        self.feed(track, (100., 100.2, 100.4), velocity=(0., .01))
        self.assertIsNotNone(track.estimate(100.4, allow_preaim=True))
        self.assertEqual(len(track.rows), 3)

    def test_short_heading_changes_are_not_promoted_to_turn_predictions(self):
        track = StructuredTargetMotion(35)
        self.feed(track, (0., .2, .4), heading_rate=.1)
        state = track.estimate(.4, allow_preaim=True)
        self.assertAlmostEqual(state['heading_radians'], .04)
        self.assertEqual(state['turn_rate_rad_s'], 0.)
        self.assertFalse(state['turn_rate_supported'])

    def test_impossible_speed_and_incoherent_position_jumps_wait_for_more_evidence(self):
        for positions in ([0., .1, .2], [0., .01, 0.]):
            with self.subTest(positions=positions):
                track = StructuredTargetMotion(35)
                for i, position in enumerate(positions):
                    track.update({'observed_game_clock': i*.2, 'position_native': [position/.03, 0., 0.],
                                  'target_ui_id': 7}, 0., context=('battle', 1), sequence=i, native_unit_km=.03)
                self.assertIsNone(track.estimate(.4, allow_preaim=True))

    def test_new_target_battle_or_long_observation_gap_cannot_reuse_quick_velocity(self):
        for target, context, clock in ((8, ('battle', 1), .6), (7, ('battle', 2), .6), (7, ('battle', 1), 1.5)):
            with self.subTest(target=target, context=context, clock=clock):
                track = StructuredTargetMotion(35)
                self.feed(track, (0., .2, .4))
                self.assertIsNotNone(track.estimate(.4, allow_preaim=True))
                self.feed(track, (clock,), target=target, context=context, start_sequence=3)
                self.assertIsNone(track.estimate(clock, allow_preaim=True))

    def test_final_displacement_cannot_use_fallback_even_with_forged_span(self):
        track = StructuredTargetMotion(35)
        self.feed(track, (0., .2, .4))
        state = track.estimate(.4, allow_preaim=True)
        state['history_span_s'] = 5.
        state['final_fire_eligible'] = True
        with self.assertRaisesRegex(ValueError, 'preaim cannot supply a final'):
            displacement(state, 5., final=True)

    def test_full_model_replaces_fallback_then_qualifies_final_history(self):
        track = StructuredTargetMotion(35)
        self.feed(track, [i*.1 for i in range(21)], velocity=(0., 10*SPEED_SCALE), acceleration=SPEED_SCALE)
        state = track.estimate(2., allow_preaim=True)
        self.assertEqual(state['model_kind'], 'full_quadratic_endpoint')
        self.assertAlmostEqual(state['velocity_km_s'][1]/SPEED_SCALE, 12.)
        self.assertFalse(state['final_fire_eligible'])
        self.feed(track, [i*.1 for i in range(21, 61)], velocity=(0., 10*SPEED_SCALE),
                  acceleration=SPEED_SCALE, start_sequence=21)
        state = track.estimate(6., allow_preaim=True)
        self.assertTrue(state['final_fire_eligible'])
        self.assertTrue(state['acceleration_evidence']['acceleration_supported'])
        self.assertGreater(displacement(state, 5., final=True)[1], displacement(state, 5.)[1])

    def test_stale_quick_measurement_is_rejected(self):
        track = StructuredTargetMotion(35)
        self.feed(track, (0., .2, .4))
        with self.assertRaisesRegex(ValueError, 'expired'):
            track.estimate(.66, allow_preaim=True)

    def test_recorded_stationary_measurements_reach_quick_readiness_before_full_model(self):
        # These are the first archived qualified aim measurements. Earlier
        # post-lock warmup geometry was not logged: this is NOT a counterfactual
        # proof of the exact time the original camera would have settled.
        source = ROOT/'evidence/telemetry/trials/director-training-20261205T102647Z/director-training.jsonl'
        rows = [json.loads(line) for line in source.read_text(encoding='utf8').splitlines()]
        aims = [row for row in rows if row['kind'] == 'aim'][:60]
        track = StructuredTargetMotion(35)
        first_quick = first_full = None
        start = aims[0]['measurement']['observed_game_clock']
        for i, row in enumerate(aims):
            measurement, old_state = row['measurement'], row['motion']
            unit = old_state['position_km'][0]/measurement['position_native'][0]
            self.assertAlmostEqual(unit, .03)
            track.update(measurement, old_state['heading_radians'], context=tuple(old_state['context']),
                         sequence=i, native_unit_km=unit)
            quick = track.estimate(row['at'], allow_preaim=True)
            full = track.estimate(row['at'])
            if quick is not None and first_quick is None:
                first_quick = measurement['observed_game_clock']-start
                self.assertFalse(quick['final_fire_eligible'])
                self.assertLess(sum(v*v for v in quick['velocity_km_s'])**.5/SPEED_SCALE, .1)
            if full is not None and first_full is None:
                first_full = measurement['observed_game_clock']-start
        self.assertIsNotNone(first_quick)
        self.assertIsNotNone(first_full)
        self.assertGreaterEqual(first_quick, .4-1e-9)
        self.assertLess(first_quick, .7)
        self.assertGreaterEqual(first_full, 2.)
        self.assertGreater(first_full-first_quick, 1.3)


class InitialPreaimIntegrationTests(unittest.TestCase):
    def fixture(self, frames=5):
        f = aim_fixtures.StructuredMainAimTests()
        f.setUp()
        for sequence in range(frames):
            f.sample(sequence)
            result = f.prepare()['main_preparation']
        return f, result

    def test_locked_initial_preaim_is_the_selected_body_region_after_short_history(self):
        f, prepared = self.fixture()
        self.assertEqual(prepared['state'], 'structured_aim_ready')
        self.assertEqual(prepared['lead']['aim_part'], 'upper_belt')
        self.assertEqual(prepared['motion']['model_kind'], 'short_window_constant_velocity')
        self.assertEqual(prepared['lead']['motion_model_kind'], 'short_window_constant_velocity')
        self.assertFalse(prepared['lead']['final'])
        self.assertFalse(prepared['lead']['motion_final_fire_eligible'])
        self.assertIsNone(f.core.make_lead(prepared, 5., final=True))

    def test_ready_turrets_do_not_promote_quick_preaim_to_final_plan(self):
        f, prepared = self.fixture()
        clock = NS(now=.4)
        actor = MainWeaponExecutor(f.core, max_shots=1, clock=lambda: clock.now)
        actor.observe(prepared, f.world, f.frame,
                      {'ready_ui_gun_ids': [0, 1, 2, 3], 'ui_ready_and_aimed_gun_ids': [0, 1, 2, 3]},
                      f.world.sequence, f.now, anchor_game=f.now, anchor_monotonic=clock.now, allow_final=True)
        self.assertIsNone(actor.pending)
        self.assertIsNone(actor.candidate)
        self.assertEqual(actor.cadence.interval, .8)
        self.assertEqual(actor.events[-1]['kind'], 'aim')
        self.assertFalse(any(e['kind'] == 'final_plan' for e in actor.events))

    def test_direct_release_check_rejects_forged_final_quick_lead(self):
        f, prepared = self.fixture()
        prepared = copy.deepcopy(prepared)
        prepared['lead']['final'] = True
        result = f.core.check_release(prepared, f.world, f.frame, 5., f.now,
                                      trajectory_complete=True, settled_seconds=1., final_started_at=f.now-.2,
                                      ready_gun_ids=(0, 1, 2, 3))
        self.assertFalse(result['conditions']['final_motion_history'])
        self.assertFalse(result['weapon_release_authorized'])

    def test_two_second_history_qualifies_then_longer_fit_takes_over(self):
        f, prepared = self.fixture(21)
        self.assertEqual(prepared['motion']['model_kind'], 'short_turn_endpoint')
        self.assertTrue(f.core.make_lead(prepared, 5., final=True)['final'])
        self.assertFalse(prepared['motion']['weapon_release_authorized'])
        for sequence in range(21, 51):
            f.sample(sequence)
            prepared = f.prepare()['main_preparation']
        final = f.core.make_lead(prepared, 5., final=True)
        self.assertIsNotNone(final)
        self.assertTrue(final['final'])
        self.assertTrue(final['motion_final_fire_eligible'])

    def test_acquisition_quick_history_is_retained_after_lock(self):
        f = aim_fixtures.StructuredMainAimTests()
        f.setUp()
        for sequence in range(5):
            f.sample(sequence)
            prepared = f.core.prepare(f.world, f.frame, 7, f.reply, None, None, f.now, observe_only=True)
        self.assertEqual(prepared['state'], 'acquisition_motion_ready')
        self.assertNotIn('lead', prepared)
        f.sample(5)
        prepared = f.prepare()['main_preparation']
        self.assertEqual(prepared['state'], 'structured_aim_ready')
        self.assertEqual(prepared['motion']['model_kind'], 'short_window_constant_velocity')


if __name__ == '__main__':
    unittest.main()
