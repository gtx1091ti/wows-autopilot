import copy
import unittest
from dataclasses import replace
from tests.test_main_fire_control import synthetic_frame
from tests import test_projection_geometry
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.main_fire_control import MainLockObservation
from wows_autopilot.structured_main_aim import StructuredMainAim, StructuredAimModel
from wows_autopilot.coarse_aim_points import ShipDimensions
from wows_autopilot.weapon_coordinator import WeaponCoordinator
from wows_autopilot.weapon_orders import Target, Opportunity
from wows_autopilot.aim_feedback import FeedbackConfig


class StructuredMainAimTests(unittest.TestCase):
    def setUp(self):
        self.core = StructuredMainAim({7001: StructuredAimModel(ShipDimensions(263, 8, parameter_id=7001), 35)},
                                     build='synthetic', ammo_id=42)
        self.coordinator = WeaponCoordinator(FeedbackConfig(10, 2, 1, 1, .2), structured_main=self.core)
        self.builder = WorldBuilder()

    def sample(self, sequence, target_id=7, battle=1):
        now = 100+sequence*.1
        frame, utc = synthetic_frame(sequence, now)
        frame['battle_serial'] = battle
        frame['visible_ships'][1]['uiId'] = target_id
        world = self.builder.build(frame, utc)
        world = replace(world, native_unit_km=.03, ships=tuple(
            replace(s, metric_xz_km=(-1.32, -6.), distance_km=12.56) if not s.own else
            replace(s, metric_xz_km=(.75, 6.39)) for s in world.ships))
        projection, _, _ = test_projection_geometry.ProjectionGeometryTests().fixture()
        projection['projection_game_clock'] = now
        projection['target_reference'].update(read_finished_game_clock=now, target_ui_id=target_id,
                                               map_position={'yaw': 0.})
        reply = {'context': ('test', battle, target_id), 'decision': {'target_id': target_id},
                 'projection': projection, 'projection_tick': sequence}
        lock = MainLockObservation('test/'+str(battle), sequence, target_id, 'synthetic lock', True)
        self.world, self.frame, self.reply, self.lock, self.now = world, frame, reply, lock, now

    def prepare(self, reply=True, **kwargs):
        ident = self.lock.target_id
        op = Opportunity('main', ident, self.world.sequence, self.lock.context, self.now+1, self.now,
                         'synthetic global selection', ammo_id=42, mount_ids=(0,))
        return self.coordinator.prepare(self.world, self.frame, [Target(ident, 'Battleship', 12., 1.)],
            [op], main_lock=self.lock, now_game=self.now,
            main_projection_reply=self.reply if reply else None, structured_aim_part=kwargs.pop('structured_aim_part','upper_belt'), **kwargs)

    def warmed(self):
        for sequence in range(61):
            self.sample(sequence)
            result = self.prepare()
        return result

    def test_selected_anchor_is_kept_for_its_own_automatic_region_only(self):
        p=dict(self.warmed()['main_preparation'],aim_selection_mode='auto')
        self.core.selection=dict(selected_part='superstructure',anchor_m=(0.,7.95,0.))
        self.core.ammo_type='CS'
        pre=self.core.make_lead(p,4.,aim_part='superstructure')
        self.assertAlmostEqual(pre['aim_height_m'],7.95)
        explicit=self.core.make_lead(dict(p,aim_selection_mode='explicit'),4.,aim_part='superstructure')
        self.assertNotAlmostEqual(explicit['aim_height_m'],7.95)
        other=self.core.make_lead(p,4.,aim_part='upper_belt')
        self.assertNotAlmostEqual(other['aim_height_m'],7.95)
        self.core._region=lambda kind,pose,part:dict(selected_part='superstructure',anchor_m=(0.,7.95,0.))
        final=self.core.make_lead(p,4.,aim_part='superstructure',final=True,reselect=True)
        self.assertAlmostEqual(final['aim_height_m'],pre['aim_height_m'])

    def test_brief_fit_requires_current_lock_and_does_not_survive_subject_change(self):
        self.core.select_observation(('test',1,7))
        for sequence in range(8):
            self.sample(sequence)
            p=self.core.prepare(self.world,self.frame,7,self.reply,self.lock,.62,self.now)
            if sequence<7:
                self.assertFalse((p.get('motion') or {}).get('final_fire_eligible',False))
        self.assertEqual(p['motion']['model_kind'],'brief_projection_velocity')
        self.assertIsNotNone(self.core.make_lead(p,.62,final=True))
        self.assertIsNone(self.core.make_lead(p,2.,final=True))
        self.sample(8)
        absent=self.core.prepare(self.world,self.frame,7,self.reply,None,.62,self.now)
        self.assertEqual(absent['state'],'waiting_for_matching_lock')
        self.core.select_observation(None)
        self.core.select_observation(('test',1,7))
        self.sample(9)
        fresh=self.core.prepare(self.world,self.frame,7,self.reply,self.lock,.62,self.now)
        self.assertFalse((fresh.get('motion') or {}).get('final_fire_eligible',False))

    def test_global_coordinator_uses_structural_geometry_without_legacy_motion(self):
        result = self.warmed()
        self.assertIsNone(self.coordinator.motion)
        self.assertEqual(result['main_preparation']['state'], 'structured_aim_ready')
        self.assertEqual(result['world_aim_request']['target_id'], 7)
        self.assertEqual(result['camera_reservation']['purpose'], 'main_aim')
        self.assertFalse(result['weapon_release_authorized'])
        self.assertFalse(result['main_preparation']['lead']['final'])
        self.assertLess(abs(result['target_motion_estimate']['velocity_km_s'][0]), 1e-7)

    def test_missing_new_projection_never_falls_back_to_old_map_prediction(self):
        self.warmed()
        self.sample(61)
        result = self.prepare(reply=False)
        self.assertEqual(result['main_preparation']['state'], 'waiting_for_new_projection')
        self.assertIsNone(result['world_aim_request'])
        self.assertIsNone(result['target_motion_estimate'])
        self.assertEqual(result['projection_decision']['target_id'], 7)

    def test_unresolved_projected_turn_only_holds_current_aim(self):
        for sequence in range(25):
            self.sample(sequence)
            self.reply['projection']['target_reference']['map_position']['yaw'] = sequence * .05
            result = self.prepare()
        prep = result['main_preparation']
        self.assertIn('motion_fit_rejected: unresolved motion fit', prep['waiting_reasons'])
        self.assertIsNone(result['world_aim_request'])
        self.assertFalse(result['weapon_release_authorized'])
        self.assertEqual(result['projection_decision']['target_id'], 7)
        for sequence in range(25, 65):
            self.sample(sequence)
            self.reply['projection']['target_reference']['map_position']['yaw'] = 1.2
            result = self.prepare()
        self.assertEqual(result['main_preparation']['state'], 'structured_aim_ready')

    def test_new_battle_with_same_target_id_discards_motion_and_frozen_lead(self):
        prepared = self.warmed()['main_preparation']
        lead = self.core.make_lead(prepared, 5., final=True)
        self.sample(0, battle=2)
        result = self.prepare()
        self.assertEqual(result['main_preparation']['state'], 'warming_motion_history')
        with self.assertRaisesRegex(ValueError, 'context changed'):
            self.core.project_solution(prepared, lead, self.now)

    def test_old_target_projection_cannot_follow_new_global_order(self):
        self.warmed()
        old_reply = copy.deepcopy(self.reply)
        self.sample(61, target_id=8)
        self.reply = old_reply
        with self.assertRaisesRegex(ValueError, 'another battle or target'):
            self.prepare()

    def test_stale_geometry_rejected_even_with_fresh_full_frame(self):
        self.warmed()
        self.sample(61)
        self.reply['projection']['projection_game_clock'] -= .4
        self.reply['projection']['target_reference']['read_finished_game_clock'] -= .4
        with self.assertRaisesRegex(ValueError, 'advance|expired'):
            self.prepare()

    def test_unlocked_or_unsupported_target_does_not_get_an_aim_request(self):
        self.sample(0)
        self.lock = replace(self.lock, semantics_verified=False)
        result = self.prepare()
        self.assertEqual(result['main_preparation']['state'], 'waiting_for_matching_lock')
        self.assertIsNone(result['world_aim_request'])
        self.sample(1)
        self.world = replace(self.world, ships=tuple(replace(s, parameter_id=999) if not s.own else s for s in self.world.ships))
        result = self.prepare()
        self.assertEqual(result['main_preparation']['state'], 'target_model_unavailable')

    def test_legacy_prediction_cannot_override_selected_engine(self):
        self.sample(0)
        with self.assertRaisesRegex(ValueError, 'legacy'):
            self.prepare(main_prediction=object())

    def test_current_flight_time_is_not_hidden_by_frozen_lead(self):
        prepared = self.warmed()['main_preparation']
        frozen = self.core.make_lead(prepared, 5., final=True)
        self.sample(61)
        self.frame['components']['global']['aimAssist'][0]['data']['collisionTime'] = 6.
        result = self.prepare(structured_final_lead=frozen)['main_preparation']
        self.assertEqual(result['lead']['flight_time_s'], 5.)
        self.assertEqual(result['flight_time_game_s'], 6.)

    def test_destroyer_auto_selection_survives_final_lead_creation(self):
        for sequence in range(61):
            self.sample(sequence)
            result=self.prepare(structured_aim_part='auto')
        p=result['main_preparation']
        self.assertEqual(p['lead']['aim_part'],'mid_upper_hull')
        final=self.core.make_lead(p,5.,final=True,reselect=True)
        self.assertEqual(final['aim_part'],'mid_upper_hull')
        self.assertEqual(final['impact_selection']['impact_pose']['pose_epoch'],'expected_impact')
        self.assertTrue(final['impact_selection']['impact_pose']['final_acceleration_model'])

    def test_auto_policy_uses_predicted_turn_before_selecting_band(self):
        from math import pi
        from tests.test_impact_aim_policy import GeometryFixture
        old=self.core.models[7001]
        self.core.models[7001]=StructuredAimModel(old.dimensions,35,GeometryFixture())
        for sequence in range(61):
            self.sample(sequence)
            self.world=replace(self.world,ships=tuple(replace(s,kind='Battleship') if not s.own else s for s in self.world.ships))
            self.reply['projection']['target_reference']['map_position']['yaw']=(72-2*sequence*.1)*pi/180
            result=self.prepare(structured_aim_part='auto')
        p=result['main_preparation']
        self.assertEqual(p['lead']['aim_part'],'superstructure')
        self.assertLess(p['armor_selection']['impact_pose']['aspect_degrees'],45.)

    def test_test_range_limit_is_enforced_before_aiming(self):
        self.core.max_engagement_range_km=16.
        self.sample(0)
        self.world=replace(self.world,ships=tuple(replace(s,distance_km=16.01) if not s.own else s for s in self.world.ships))
        result=self.prepare()
        self.assertEqual(result['main_preparation']['state'],'waiting_for_engagement_range')
        self.assertIsNone(result['world_aim_request'])

    def test_acquisition_history_is_ready_on_first_locked_projection(self):
        for sequence in range(31):
            self.sample(sequence)
            projection,_,_=test_projection_geometry.ProjectionGeometryTests().fixture(fov=1.24)
            projection['projection_game_clock']=self.now
            projection['target_reference'].update(read_finished_game_clock=self.now,map_position={'yaw':0.})
            projection['target_reference']['camera']['isBinocular']=False
            self.reply['projection']=projection
            p=self.core.prepare(self.world,self.frame,7,self.reply,None,None,self.now,observe_only=True)
            self.assertNotIn('lead',p)
        self.assertEqual(p['state'],'acquisition_motion_ready')
        self.sample(31)
        p=self.prepare()['main_preparation']
        self.assertEqual(p['state'],'structured_aim_ready')
        self.assertGreaterEqual(p['motion']['history_span_s'],2.)
        self.assertEqual(p['lead']['aim_part'],'upper_belt')

    def test_managed_observation_preserves_zoom_history_but_not_switch_or_shot(self):
        self.core.select_observation(('test',1,7))
        for i in range(20):
            self.sample(i)
            projection,_,_=test_projection_geometry.ProjectionGeometryTests().fixture(fov=1.24)
            projection['projection_game_clock']=self.now
            projection['target_reference'].update(read_finished_game_clock=self.now,map_position={'yaw':0.})
            projection['target_reference']['camera']['isBinocular']=False
            self.reply['projection']=projection
            self.core.prepare(self.world,self.frame,7,self.reply,None,None,self.now,observe_only=True)
        self.sample(20)
        p=self.prepare()['main_preparation']
        self.assertEqual(p['motion']['model_kind'],'short_turn_endpoint')
        self.assertTrue(p['motion']['final_fire_eligible'])
        self.assertIsNotNone(self.core.make_lead(p,5.,final=True))
        self.assertFalse(self.core.global_tracks)
        self.core.select_observation(None)
        self.assertFalse(self.core.projection_tracks)
        self.assertEqual(self.core.prepare(self.world,self.frame,7,self.reply,None,None,self.now,
            observe_only=True)['state'],'observation_inactive')
        self.core.select_observation(('test',1,8))
        self.sample(21,target_id=8)
        self.assertEqual(self.prepare()['main_preparation']['state'],'warming_motion_history')
        self.core.select_observation(('test',1,7))
        self.sample(22)
        self.assertEqual(self.prepare()['main_preparation']['state'],'warming_motion_history')

    def test_acquisition_history_cannot_transfer_to_another_target(self):
        for sequence in range(31):
            self.sample(sequence)
            self.core.prepare(self.world,self.frame,7,self.reply,None,None,self.now,observe_only=True)
        self.sample(31,target_id=8)
        self.assertEqual(self.prepare()['main_preparation']['state'],'warming_motion_history')

    def test_invalid_acquisition_geometry_never_seeds_motion(self):
        self.sample(0)
        self.reply['projection']['target_reference']['camera']['isAnimating']=True
        p=self.core.prepare(self.world,self.frame,7,self.reply,None,None,self.now,observe_only=True)
        self.assertEqual(p['state'],'acquisition_motion_unavailable')
        self.assertIsNone(self.core.track.latest)

    def test_final_reselection_keeps_equivalent_preaim_region(self):
        from tests.test_impact_aim_policy import GeometryFixture
        class NearlyEqualGeometry(GeometryFixture):
            def evaluate(self,incoming,parts):
                reports=super().evaluate(incoming,parts)
                for r in reports:
                    r['scenarios'][0]['contacts'][0]['impact_angle_from_normal_degrees']=11. if r['part'].startswith('aft') else 13.
                return reports
        original=self.core.models[7001]
        self.core.models[7001]=StructuredAimModel(original.dimensions,35,NearlyEqualGeometry())
        p=self.warmed()['main_preparation']
        p.update(aim_selection_mode='auto',target_kind='Cruiser',firing_origin_km=(-12.,-6.))
        lead=self.core.make_lead(p,5.,final=True,aim_part='forward_waterline_belt',reselect=True)
        self.assertEqual(lead['aim_part'],'forward_waterline_belt')
        self.assertEqual(self.core.selection['selected_part'],'forward_waterline_belt')

    def test_short_target_round_trip_retains_own_projection_history_only(self):
        original=self.warmed()['main_preparation']
        original_track=self.core.track
        self.sample(61,target_id=8)
        other=self.prepare()['main_preparation']
        self.assertIsNot(self.core.track,original_track)
        self.assertIsNone(other['motion'])
        self.sample(62,target_id=7)
        returned=self.prepare()['main_preparation']
        self.assertIs(self.core.track,original_track)
        self.assertEqual(returned['state'],'structured_aim_ready')
        self.assertTrue(returned['motion']['final_fire_eligible'])
        self.assertGreaterEqual(returned['motion']['history_span_s'],4.5)
        self.assertEqual(returned['target_id'],original['target_id'])

    def test_long_unobserved_gap_still_requires_new_final_history(self):
        self.warmed()
        self.sample(61,target_id=8);self.prepare()
        self.sample(85,target_id=7)
        returned=self.prepare()['main_preparation']
        self.assertEqual(returned['state'],'warming_motion_history')
        self.assertEqual(len(self.core.track.rows),1)

    def test_capture_change_cannot_reuse_old_target_history(self):
        self.warmed();self.sample(61)
        self.frame['probe_sampling']={'capture_limits':{'id':'new-capture'}}
        returned=self.prepare()['main_preparation']
        self.assertEqual(returned['state'],'warming_motion_history')
        self.assertEqual(len(self.core.track.rows),1)

    def observe_global_fixture(self,sequence):
        self.sample(sequence)
        target=next(s for s in self.world.ships if not s.own)
        own=next(s for s in self.world.ships if s.own)
        one=replace(target,map_xy=(.45+sequence*.0001,.6),heading_degrees=90.)
        two=replace(target,entity_id=8,map_xy=(.6-sequence*.0002,.5),heading_degrees=270.)
        self.world=replace(self.world,map_width_km=36.,map_height_km=48.,ships=(own,one,two))
        self.frame['visible_ships'].append(dict(self.frame['visible_ships'][1],uiId=8))
        return self.core.observe_world(self.world,self.frame,self.now)

    def test_global_histories_survive_no_camera_or_order_and_seed_first_projection(self):
        for sequence in range(0,51,5):
            observed=self.observe_global_fixture(sequence)
            self.assertEqual(observed['observed_target_ids'],[7,8])
        # No selected target, calibrated projection or camera input was needed.
        self.assertIsNone(self.core.context)
        self.assertIsNone(self.core.track)
        self.assertEqual(len(self.core.global_tracks[7]['track'].rows),11)
        p=self.prepare()['main_preparation']
        self.assertEqual(p['state'],'structured_aim_ready')
        self.assertEqual(p['motion']['model_kind'],'global_map_preaim_seed')
        self.assertAlmostEqual(p['motion']['velocity_km_s'][0],.036,places=7)
        self.assertFalse(p['motion']['final_fire_eligible'])
        self.assertEqual(p['motion']['kinematics_observed_at'],self.world.game_clock)
        self.assertIsNone(self.core.make_lead(p,5.,final=True))
        second=self.core.global_tracks[8]['track'].estimate(self.now,allow_preaim=True)
        self.assertAlmostEqual(second['velocity_km_s'][0],-.072,places=7)
        self.assertEqual(len(self.core.track.rows),1)

    def test_missing_projection_never_promotes_global_history_to_camera_geometry(self):
        for sequence in range(0,51,5):self.observe_global_fixture(sequence)
        p=self.prepare(reply=False)['main_preparation']
        self.assertEqual(p['state'],'waiting_for_new_projection')
        self.assertIsNone(p['motion'])

    def test_disappeared_target_global_history_is_not_extrapolated_as_visible(self):
        for sequence in range(0,51,5):self.observe_global_fixture(sequence)
        self.sample(55)
        self.world=replace(self.world,map_width_km=36.,map_height_km=48.,
            ships=tuple(s for s in self.world.ships if s.own))
        self.frame['visible_ships']=[s for s in self.frame['visible_ships'] if s['uiId']==self.world.own_id]
        self.core.observe_world(self.world,self.frame,self.now)
        self.assertEqual(self.core.global_tracks,{})


if __name__ == '__main__':
    unittest.main()
