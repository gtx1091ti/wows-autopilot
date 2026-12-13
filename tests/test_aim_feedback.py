import unittest,json
from pathlib import Path
from dataclasses import replace
from math import sin,cos
from wows_autopilot.aim_feedback import AimQuery,FeedbackConfig,AimFeedback,extract_query

class AimFeedbackTests(unittest.TestCase):
    def setUp(self):
        self.config=FeedbackConfig(10,2,1,.5,0)
        self.query=AimQuery('battle',1,0,0,42,7,5,(0,0),(.25,10),True)

    def test_game_time_is_used_without_extra_compression(self):
        result=AimFeedback(self.config).update(self.query,7,42,lambda t:(.05*t,10),0)
        self.assertEqual(result['desired_impact_position_km'],(.25,10))
        self.assertEqual(result['next_aim_position_km'],(.275,10))

    def test_nearby_water_query_is_not_target_alignment(self):
        q=replace(self.query,hit_position_km=(0,2),flight_time_game_s=.89)
        r=AimFeedback(self.config).update(q,7,42,lambda t:(.05*t,10),0)
        self.assertGreater(r['spatial_residual_m'],7900);self.assertEqual(r['state'],'adjust')

    def test_duplicate_frame_cannot_supply_stability(self):
        loop=AimFeedback(self.config);predict=lambda t:(.05*t,10)
        loop.update(self.query,7,42,predict,0)
        self.assertEqual(loop.update(self.query,7,42,predict,0)['state'],'duplicate_ignored')
        q=replace(self.query,source_frame=2,observed_at=.5,hit_position_km=(.275,10))
        r=loop.update(q,7,42,lambda t:(.025+.05*t,10),.5)
        self.assertEqual(r['state'],'geometric_candidate_converged');self.assertFalse(r['weapon_release_authorized'])

    def test_horizontal_match_cannot_hide_wrong_aim_height(self):
        loop=AimFeedback(replace(self.config,height_tolerance_native=.05))
        for n in range(4):
            query=replace(self.query,source_frame=n,observed_at=n*.5,hit_height_native=.8)
            result=loop.update(query,7,42,lambda t:(.25,10),n*.5,target_height_native=0,height_reference_id='waterline')
        self.assertTrue(result['horizontal_tolerance_met'])
        self.assertFalse(result['height_tolerance_met'])
        self.assertEqual(result['stable_samples'],0)
        self.assertEqual(result['geometry_dimensions'],3)
        for n in (4,5):
            query=replace(query,source_frame=n,observed_at=n*.5,hit_height_native=.02)
            result=loop.update(query,7,42,lambda t:(.25,10),n*.5,target_height_native=0,height_reference_id='waterline')
        self.assertEqual(result['state'],'geometric_candidate_converged')
        self.assertFalse(result['weapon_release_authorized'])

    def test_missing_height_and_changed_reference_do_not_reuse_convergence(self):
        loop=AimFeedback(replace(self.config,height_tolerance_native=.05))
        result=loop.update(self.query,7,42,lambda t:(.25,10),0,target_height_native=0,height_reference_id='waterline')
        self.assertEqual(result['state'],'height_reference_unavailable')
        for n in (2,3):
            query=replace(self.query,source_frame=n,observed_at=n*.5,hit_height_native=0)
            result=loop.update(query,7,42,lambda t:(.25,10),n*.5,target_height_native=0,height_reference_id='waterline')
        self.assertEqual(result['state'],'geometric_candidate_converged')
        query=replace(query,source_frame=4,observed_at=2)
        result=loop.update(query,7,42,lambda t:(.25,10),2,target_height_native=0,height_reference_id='different_part')
        self.assertEqual(result['stable_samples'],1)

    def test_lock_ammo_and_age_mismatches_are_rejected(self):
        for q,now,state in [(replace(self.query,locked_target_id=8),0,'target_lock_changed'),
                            (replace(self.query,ammo_id=43),0,'weapon_or_ammo_changed'),
                            (self.query,2,'stale_query')]:
            r=AimFeedback(self.config).update(q,7,42,lambda t:(.05*t,10),now)
            self.assertEqual(r['state'],state)

    def test_observation_only_does_not_exhaust_actual_adjustment_budget(self):
        loop=AimFeedback(self.config)
        for n in range(80):
            query=replace(self.query,source_frame=n,observed_at=n*.5)
            result=loop.update(query,7,42,lambda t:(5,10),n*.5)
        self.assertEqual(result['state'],'adjust')
        self.assertEqual(loop.updates,0)

    def test_sent_adjustments_are_bounded_and_cannot_be_double_counted(self):
        loop=AimFeedback(replace(self.config,max_updates=2))
        for n in range(2):
            query=replace(self.query,source_frame=n,observed_at=n*.5)
            loop.update(query,7,42,lambda t:(5,10),n*.5)
            loop.record_adjustment('battle',n,7,42)
            with self.assertRaises(ValueError):loop.record_adjustment('battle',n,7,42)
        result=loop.update(replace(self.query,source_frame=2,observed_at=1),7,42,lambda t:(5,10),1)
        self.assertEqual(result['state'],'adjustment_budget_exhausted')

    def test_archived_time_distance_only_frame_is_insufficient(self):
        root=Path(__file__).resolve().parents[1]
        f=json.loads((root/'evidence/telemetry/v2-visible-enemy.json').read_text(encoding='utf-8'))
        r=extract_query(f,38489)
        self.assertFalse(r['usable_for_fire_feedback']);self.assertIn('predicted_hit_position',r['missing'])

    def test_fire_latency_changes_impact_time_without_duplicating_native_lock_translation(self):
        config=replace(self.config,fire_input_latency_s=.2)
        result=AimFeedback(config).update(self.query,7,42,lambda t:(.05*t,10),0)
        self.assertAlmostEqual(result['desired_impact_position_km'][0],.26)
        self.assertAlmostEqual(result['next_aim_position_km'][0],.275)
        self.assertAlmostEqual(result['desired_reticle_offset_km'][0],.25)
        self.assertAlmostEqual(result['spatial_residual_m'],0)

    def test_query_age_and_native_following_do_not_create_spurious_lead_correction(self):
        result=AimFeedback(replace(self.config,fire_input_latency_s=.2)).update(self.query,7,42,lambda t:(.05*t,10),.8)
        self.assertAlmostEqual(result['spatial_residual_m'],0)
        self.assertTrue(result['prediction_update_is_not_camera_command'])

    def test_flight_time_of_current_reticle_drives_only_the_missing_relative_lead(self):
        result=AimFeedback(self.config).update(replace(self.query,flight_time_game_s=6),7,42,lambda t:(.05*t,10),0)
        self.assertAlmostEqual(result['current_reticle_offset_km'][0],.25)
        self.assertAlmostEqual(result['desired_reticle_offset_km'][0],.30)
        self.assertAlmostEqual(result['relative_aim_error_km'][0],.05)

    def test_scheduled_release_uses_future_part_but_current_ship_center_reference(self):
        center=lambda t:(.05*t,10)
        part=lambda t:(.05*t+.1,10)
        result=AimFeedback(self.config).update(self.query,7,42,center,0,
            impact_position_at=part,planned_fire_at=1)
        self.assertAlmostEqual(result['desired_reticle_offset_km'][0],.35)
        self.assertAlmostEqual(result['current_reticle_offset_km'][0],.25)
        self.assertEqual(result['aim_request_fire_at_game_clock'],1)
        late=AimFeedback(self.config).update(self.query,7,42,center,0,planned_fire_at=.1)
        self.assertEqual(late['state'],'insufficient_time_for_scheduled_aim')

    def test_native_hull_relative_hold_does_not_need_correction_for_uniform_turning(self):
        omega=.1;speed=.03
        center=lambda t:(speed/omega*(1-cos(omega*t)),10+speed/omega*sin(omega*t))
        query=replace(self.query,hit_position_km=center(5))
        result=AimFeedback(self.config).update(query,7,42,center,0,heading_at=lambda t:omega*t,planned_fire_at=1)
        self.assertLess(result['spatial_residual_m'],1e-8)
        self.assertEqual(result['residual_coordinate_frame'],'locked_target_ship_xz')
        for i in (0,1):
            self.assertAlmostEqual(result['current_reticle_offset_ship_km'][i],result['desired_reticle_offset_ship_km'][i])
            self.assertAlmostEqual(result['next_aim_position_km'][i],center(5.5)[i])

    def test_observation_gap_cannot_reuse_old_stability(self):
        loop=AimFeedback(self.config);loop.update(self.query,7,42,lambda t:(.05*t,10),0)
        q=replace(self.query,source_frame=2,observed_at=3,hit_position_km=(.4,10))
        result=loop.update(q,7,42,lambda t:(.15+.05*t,10),3)
        self.assertEqual(result['stable_samples'],1)
