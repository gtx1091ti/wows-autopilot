"""Structured-world integration tests; generated queries are not game evidence."""
import copy
import unittest
from math import hypot
from dataclasses import replace
from datetime import datetime,timedelta,timezone
from wows_autopilot.aim_feedback import FeedbackConfig
from wows_autopilot.main_fire_control import MainFireControl,MainLockObservation,linear_prediction
from wows_autopilot.path_intercept import TargetPath
from wows_autopilot.weapon_orders import WeaponOrder
from wows_autopilot.world_state import WorldBuilder


def synthetic_frame(sequence,clock):
    utc=datetime(2026,1,1,tzinfo=timezone.utc)+timedelta(seconds=clock)
    own={'uiId':1,'teamId':0,'alive':True,'subtype':'Battleship',
         'position':{'x':-100,'y':0,'z':0},'health':{'health':100,'maxHealth':100},
         'fire_control':{'selected_ammo_ids':{'main':42},'hoop':{'isReady':True,
                          'gunPos':{'x':-100,'z':0},
                          'hitPos':{'x':(2+.05*(clock-100+5))/.03,'z':10/.03}}}}
    enemy={'uiId':7,'teamId':1,'alive':True,'subtype':'Destroyer',
           'parameter_binding':{'parameter_id':7001},
           'position':{'x':(2+.05*(clock-100))/.03,'z':10/.03},'health':{'health':100,'maxHealth':100}}
    frame={'schema':2,'utc':utc.isoformat(),'session':'test','battle_serial':1,'sequence':sequence,
           'game_clock':clock,'game_version':'synthetic','battle_started':True,'own_ship':own,
           'visible_ships':[own,enemy],'world_units':{'native_unit_meters':30},
           'components':{'global':{'aimAssist':[{'entity_id':1,'data':{'collisionTime':5,'distance':hypot(5+.05*(clock-100+5),10)}}],
                                   'selfVehicle':[{'entity_id':1,'data':{'selectedWeapon':0}}]},'visible_entities':{}}}
    return frame,utc


class MainFireControlTests(unittest.TestCase):
    def setUp(self):
        self.builder=WorldBuilder()
        f,t=synthetic_frame(1,99.5);self.old_world=self.builder.build(f,t)
        self.f,self.utc=synthetic_frame(2,100);self.world=self.builder.build(self.f,self.utc)
        self.order=WeaponOrder('main',7,'prepare','global threat selection','test/1',2,101,
                               issued_at=100,ammo_id=42,maneuver_id='engagement-a')
        self.lock=MainLockObservation('test/1',2,7,'synthetic independently validated lock fixture',True)
        self.controller=MainFireControl(FeedbackConfig(10,2,1,.5,.2))

    def run_frame(self,**kwargs):
        return self.controller.prepare(self.world,self.f,self.order,lock=self.lock,**kwargs)

    def test_bounded_propulsion_candidates_feed_final_relative_aim_feedback(self):
        from math import pi
        from wows_autopilot.propulsion import PropulsionParameters,PropulsionState
        from wows_autopilot.enemy_propulsion import EnemyPropulsionHypothesis
        from wows_autopilot.main_fire_control import propulsion_predictions
        parameters=PropulsionParameters(34.1,13.425,1.78,.445,23,11.5,2.5,2.5,2.5,2.5)
        full=EnemyPropulsionHypothesis('full','test/1',2,7,parameters,PropulsionState(20,1.78,4),4,pi/2,0,
            'synthetic propulsion parameters','unknown throttle hypothesis',7001)
        candidates=propulsion_predictions(self.world,7,[full,replace(full,name='stop',commanded_gear=0)])
        results=[MainFireControl(self.controller.feedback.config).prepare(self.world,self.f,self.order,lock=self.lock,prediction=p) for p in candidates]
        self.assertGreater(results[0]['desired_impact_position_km'][0],results[1]['desired_impact_position_km'][0])
        for result in results:
            self.assertEqual(result['missing'],[])
            self.assertEqual(result['residual_coordinate_frame'],'locked_target_ship_xz')
            self.assertFalse(result['weapon_release_authorized'])
            self.assertIsNone(result['firing_solution_valid'])

    def test_future_bow_orientation_uses_ship_center_as_lock_reference(self):
        from math import sin,cos
        from wows_autopilot.propulsion import PropulsionParameters,PropulsionState
        from wows_autopilot.enemy_propulsion import EnemyPropulsionHypothesis
        from wows_autopilot.main_fire_control import propulsion_predictions
        from wows_autopilot.coarse_aim_points import ShipDimensions
        parameters=PropulsionParameters(34.1,13.425,1.78,.445,23,11.5,2.5,2.5,2.5,2.5)
        h=EnemyPropulsionHypothesis('turn','test/1',2,7,parameters,PropulsionState(20,1.78,4),4,0,.04,
            'synthetic parameters','turning hypothesis',7001)
        dimensions=ShipDimensions(263,8,parameter_id=7001)
        prediction=propulsion_predictions(self.world,7,[h],dimensions=dimensions,aim_part='bow')[0]
        center=prediction.path.at(5.2);bow=prediction.impact_path.at(5.2);length=263*.38/15*.03
        self.assertAlmostEqual(bow[0]-center[0],length*sin(.04*5.2),places=6)
        self.assertAlmostEqual(bow[1]-center[1],length*cos(.04*5.2),places=6)
        self.f['own_ship']['fire_control']['hoop']['hitPos']['y']=prediction.impact_height_native
        order=replace(self.order,aim_height_native=prediction.impact_height_native,aim_height_source='synthetic hull',
            aim_reference_id=prediction.impact_reference_id)
        controller=MainFireControl(replace(self.controller.feedback.config,height_tolerance_native=.05))
        result=controller.prepare(self.world,self.f,order,lock=self.lock,prediction=prediction)
        self.assertEqual(result['missing'],[])
        fire_center=prediction.path.at(.2)
        for i in (0,1):self.assertAlmostEqual(result['desired_reticle_offset_km'][i],bow[i]-fire_center[i])
        self.assertFalse(result['weapon_release_authorized'])
        with self.assertRaises(ValueError):propulsion_predictions(self.world,7,[h],dimensions=replace(dimensions,parameter_id=7002),aim_part='bow')
        invalid=controller.prepare(self.world,self.f,replace(order,aim_reference_id='stern'),lock=self.lock,prediction=prediction)
        self.assertIn('prediction_part_reference_mismatch',invalid['missing'])

    def test_candidate_disagreement_does_not_issue_a_world_aim_request(self):
        a=linear_prediction(self.world,7)
        b=replace(a,model_id='another_motion',path=TargetPath([(0,2,10),(40,8,10)]))
        result=self.controller.prepare_candidates(self.world,self.f,self.order,[a,b],max_spread_m=10,lock=self.lock)
        self.assertEqual(result['state'],'candidate_predictions_disagree')
        self.assertNotIn('next_aim_position_km',result)
        self.assertFalse(result['weapon_release_authorized'])

    def test_explicit_nominal_estimate_is_not_reported_as_candidate_agreement(self):
        from wows_autopilot.final_motion_estimate import choose_final_estimate
        from wows_autopilot.target_motion import MotionEstimate
        from wows_autopilot.coarse_aim_points import ShipDimensions
        from wows_autopilot.shot_aim_event import ShotAimDispatcher,ShotAimEvent
        motion=MotionEstimate(('test',1),7,2,100,(2,10),(.05,0),(1,1),0,0,4,9,'constant_velocity',{})
        dims=ShipDimensions(263,8,parameter_id=7001)
        evidence=dict(source_frame=2,observed_at=100,state='no_resolved_speed_change',acceleration_supported=False)
        selected=choose_final_estimate(self.world,motion,dims,'upper_belt',evidence)
        p=selected['prediction'];self.f['own_ship']['fire_control']['hoop']['hitPos']['y']=p.impact_height_native
        self.controller=MainFireControl(replace(self.controller.feedback.config,height_tolerance_native=.05))
        order=replace(self.order,aim_height_native=p.impact_height_native,aim_height_source='synthetic',aim_reference_id=p.impact_reference_id)
        feedback=self.controller.prepare_estimate(self.world,self.f,order,p,selected['selection'],lock=self.lock,now_game=100.,planned_fire_at=101.)
        event=ShotAimEvent(('test',1),1,7,'upper_belt',101.,'final_shot_check');dispatcher=ShotAimDispatcher()
        kwargs=dict(locked_target_id=7,flight_time=5.,flight_time_source_frame=2,final_feedback=feedback)
        self.assertIsNone(feedback['candidate_agreement'])
        self.assertIsNone(dispatcher.prepare(event,self.world,motion,dims,100.,**kwargs)['camera_command'])
        result=dispatcher.prepare(event,self.world,motion,dims,100.,allow_nominal_final=True,**kwargs)
        self.assertEqual(result['camera_command']['decision']['source'],'final_nominal_motion_estimate')
        self.assertFalse(result['weapon_release_authorized'])

    def test_agreeing_candidates_do_not_become_multiple_independent_observations(self):
        a=linear_prediction(self.world,7)
        b=replace(a,model_id='nearby_motion',path=TargetPath([(0,2.001,10),(40,4.001,10)]))
        result=self.controller.prepare_candidates(self.world,self.f,self.order,[a,b],max_spread_m=5,lock=self.lock)
        self.assertEqual(result['stable_samples'],1)
        self.assertFalse(result['candidate_agreement']['is_statistical_confidence'])
        self.assertFalse(result['representative_is_known_actual_state'])
        again=self.controller.prepare_candidates(self.world,self.f,self.order,[a,b],max_spread_m=5,lock=self.lock)
        self.assertEqual(again['state'],'duplicate_ignored')

    def test_invalid_candidate_cannot_be_silently_discarded(self):
        a=linear_prediction(self.world,7);b=replace(a,target_id=8)
        result=self.controller.prepare_candidates(self.world,self.f,self.order,[a,b],max_spread_m=5,lock=self.lock)
        self.assertEqual(result['state'],'waiting_for_candidate_data')
        self.assertNotIn('next_aim_position_km',result)

    def test_world_builder_to_order_to_game_time_feedback(self):
        r=self.run_frame()
        self.assertEqual(r['state'],'adjust');self.assertAlmostEqual(r['spatial_residual_m'],0)
        self.assertAlmostEqual(r['next_aim_position_km'][0],2.275)
        self.f,self.utc=synthetic_frame(3,100.5);self.world=self.builder.build(self.f,self.utc)
        self.order=replace(self.order,source_frame=3,issued_at=100.5,expires_at=101.5)
        self.lock=replace(self.lock,source_frame=3)
        r=self.run_frame()
        self.assertEqual(r['state'],'geometric_candidate_converged')
        self.assertFalse(r['weapon_release_authorized']);self.assertIsNone(r['firing_solution_valid'])

    def test_older_prediction_uses_its_own_epoch(self):
        current=linear_prediction(self.world,7)
        older=replace(current,source_frame=1,observed_at=99.5,
                      path=TargetPath([(0,1.975,10),(40,3.975,10)]))
        r=self.run_frame(prediction=older,now_game=100.1)
        self.assertAlmostEqual(r['desired_impact_position_km'][0],2.265)
        self.assertAlmostEqual(r['prediction_age_s'],.6)
        self.assertAlmostEqual(r['query_age_s'],.1)

    def test_normalized_map_or_arena_coordinates_are_not_native_world(self):
        p=replace(linear_prediction(self.world,7),coordinate_frame='map_bottom_left_km')
        self.assertIn('prediction_coordinate_frame',self.run_frame(prediction=p)['missing'])

    def test_unverified_stale_or_wrong_lock_cannot_retarget(self):
        for change in ({'semantics_verified':False},{'source_frame':1},{'target_id':8},{'context':'another/1'}):
            lock=replace(self.lock,**change)
            r=self.controller.prepare(self.world,self.f,self.order,lock=lock)
            self.assertIn('verified_main_target_lock',r['missing']);self.assertEqual(r['target_id'],7)

    def test_missing_velocity_is_unknown_not_stationary(self):
        builder=WorldBuilder();world=builder.build(self.f,self.utc)
        r=self.controller.prepare(world,self.f,self.order,lock=self.lock)
        self.assertIn('target_position_and_velocity',r['missing'])

    def test_incomplete_prediction_horizon_returns_wait_not_exception(self):
        p=replace(linear_prediction(self.world,7),path=TargetPath([(0,2,10),(1,2.05,10)]))
        self.assertEqual(self.run_frame(prediction=p)['state'],'prediction_unavailable')

    def test_curved_path_used_instead_of_linear_extrapolation(self):
        p=replace(linear_prediction(self.world,7),model_id='synthetic-turn',
                  path=TargetPath([(0,2,10),(5,2.2,10.1),(6,2.2,10.15)]))
        r=self.run_frame(prediction=p)
        self.assertAlmostEqual(r['desired_impact_position_km'][0],2.2)
        self.assertAlmostEqual(r['desired_impact_position_km'][1],10.11)

    def test_camera_projection_does_not_affect_world_request(self):
        r=self.run_frame();changed=copy.deepcopy(self.f)
        changed['components']['global']['camera']=[{'entity_id':1,'data':{'yaw':2,'isBinocular':True}}]
        changed['components']['visible_entities']['7']={'screenPosition':{'behindCamera':True}}
        other=MainFireControl(self.controller.feedback.config).prepare(self.world,changed,self.order,lock=self.lock)
        self.assertEqual(r,other)

    def test_wrong_component_owner_and_inactive_weapon_rejected(self):
        for name in ('aimAssist','selfVehicle'):
            f=copy.deepcopy(self.f);f['components']['global'][name][0]['entity_id']=7
            r=self.controller.prepare(self.world,f,self.order,lock=self.lock)
            self.assertIn(name+'_owner',r['missing'])
        self.f['components']['global']['selfVehicle'][0]['data']['selectedWeapon']=2
        self.assertIn('selected_main_weapon',self.run_frame()['missing'])

    def test_missing_frame_breaks_stability(self):
        self.run_frame()
        self.controller.prepare(self.world,self.f,self.order)
        self.assertEqual(self.run_frame()['stable_samples'],1)

    def test_different_world_frame_and_inconsistent_units_rejected(self):
        self.assertIn('world_frame_mismatch',self.controller.prepare(replace(self.world,sequence=3),self.f,self.order,lock=self.lock)['missing'])
        self.f['world_units']['native_unit_meters']=15
        self.assertIn('consistent_world_units',self.run_frame()['missing'])

    def test_new_query_does_not_refresh_stale_prediction(self):
        p=replace(linear_prediction(self.world,7),observed_at=98)
        self.assertIn('fresh_prediction',self.run_frame(prediction=p)['missing'])

    def test_float32_unit_rounding_does_not_reject_real_world_scale(self):
        self.f['world_units']['native_unit_meters']=30.0000025
        self.assertNotIn('consistent_world_units',self.run_frame()['missing'])


class WeaponCoordinatorTests(unittest.TestCase):
    def setUp(self):
        from wows_autopilot.weapon_orders import Target,Opportunity
        from wows_autopilot.weapon_coordinator import WeaponCoordinator
        self.coordinator=WeaponCoordinator(FeedbackConfig(10,2,1,.5,.2))
        builder=WorldBuilder()
        for sequence,clock in ((1,99.5),(2,100)):
            f,utc=synthetic_frame(sequence,clock)
            for identity in (8,9):
                enemy=copy.deepcopy(f['visible_ships'][1]);enemy['uiId']=identity
                enemy['subtype']='Battleship';f['visible_ships'].append(enemy)
            self.world=builder.build(f,utc)
        self.f=f
        self.targets=[Target(7,'Destroyer',11.18,.2,urgent_torpedo_threat=True,threat_deadline_seconds=10),
                      Target(8,'Battleship',11.18,.7),Target(9,'Battleship',11.18,.8)]
        base=dict(source_frame=2,context='test/1',observed_at=100,expires_at=101,
                  estimate_source='synthetic tactical opportunity fixture',in_range=True,
                  line_of_fire_clear=True,mounts_ready=True,ammo_id=42)
        self.ops=[Opportunity('secondary',7,**base,disable_time_upper_seconds=6),
                  Opportunity('main',7,**base,damage_lower_bound=2000),
                  Opportunity('main',8,**base,damage_lower_bound=8000),
                  Opportunity('torpedoes',9,**base,damage_lower_bound=10000)]
        self.lock=MainLockObservation('test/1',2,8,'synthetic lock semantics fixture',True)

    def prepare(self,**kwargs):
        return self.coordinator.prepare(self.world,self.f,self.targets,self.ops,main_lock=self.lock,**kwargs)

    def test_independent_global_targets_reach_main_preparation(self):
        result=self.prepare()
        self.assertEqual({o['weapon']:o['target_id'] for o in result['orders']},
                         {'secondary':7,'main':8,'torpedoes':9})
        self.assertEqual(result['main_preparation']['target_id'],8)
        self.assertEqual(result['view_task']['target_id'],7)
        self.assertIsNone(result['world_aim_request'])
        self.assertFalse(result['weapon_release_authorized'])

    def test_confirmed_secondary_priority_releases_attention_for_main_aim(self):
        self.world=replace(self.world,ships=tuple(replace(s,secondary_priority=True) if s.entity_id==7 else s for s in self.world.ships))
        result=self.prepare()
        self.assertEqual(result['view_task']['target_id'],8)
        self.assertEqual(result['world_aim_request']['target_id'],8)
        self.assertEqual(result['world_aim_request']['coordinate_frame'],'native_world_km_xz')
        self.assertIsNone(result['main_preparation']['firing_solution_valid'])

    def test_unbounded_secondary_coverage_requests_main_help_despite_other_lock(self):
        self.ops[0]=replace(self.ops[0],disable_time_upper_seconds=None)
        result=self.prepare()
        self.assertEqual(result['main_preparation']['target_id'],7)
        self.assertIn('verified_main_target_lock',result['main_preparation']['missing'])

    def test_assessment_cannot_reintroduce_missing_target(self):
        self.world=replace(self.world,ships=tuple(s for s in self.world.ships if s.entity_id!=8))
        result=self.prepare()
        self.assertNotIn(8,[o['target_id'] for o in result['orders']])

    def test_stale_world_cannot_reuse_order_or_aim_feedback(self):
        with self.assertRaises(ValueError):self.prepare(now_game=102)

    def test_prediction_updates_and_explicit_shot_commands_are_separate(self):
        from wows_autopilot.shot_aim_event import ShotAimEvent
        from wows_autopilot.target_motion import MotionEstimate
        from wows_autopilot.coarse_aim_points import ShipDimensions
        self.world=replace(self.world,ships=tuple(replace(s,secondary_priority=True) if s.entity_id==7 else s for s in self.world.ships))
        self.coordinator.motion_identity=('test',1,2)
        self.coordinator.motion_estimates={8:MotionEstimate(('test',1),8,2,100,(2,10),(.05,0),(0,0),0,0,4,9,'constant_velocity',{})}
        self.assertIsNone(self.prepare()['shot_aim_dispatch']['camera_command'])
        event=ShotAimEvent(('test',1),1,8,'upper_belt',101)
        result=self.prepare(main_aim_event=event,main_ship_dimensions=ShipDimensions(263,8))
        self.assertTrue(result['world_aim_request_is_prediction_only'])
        self.assertEqual(result['shot_aim_dispatch']['state'],'single_placement_requested')
        self.assertEqual(result['shot_aim_dispatch']['camera_command']['target_id'],8)
        self.assertFalse(result['weapon_release_authorized'])
        result=self.prepare(main_aim_event=event,main_ship_dimensions=ShipDimensions(263,8))
        self.assertIsNone(result['shot_aim_dispatch']['camera_command'])
        self.assertEqual(result['shot_aim_dispatch']['state'],'hold_existing_aim')

    def test_final_candidates_reach_one_projection_command_with_consistent_release_time(self):
        from math import pi
        from wows_autopilot.shot_aim_event import ShotAimEvent
        from wows_autopilot.target_motion import MotionEstimate
        from wows_autopilot.propulsion import PropulsionParameters,PropulsionState
        from wows_autopilot.enemy_propulsion import EnemyPropulsionHypothesis
        from wows_autopilot.main_fire_control import propulsion_predictions
        from wows_autopilot.coarse_aim_points import ShipDimensions
        self.world=replace(self.world,ships=tuple(replace(s,secondary_priority=True) if s.entity_id==7 else s for s in self.world.ships))
        self.coordinator.main=MainFireControl(replace(self.coordinator.main.feedback.config,height_tolerance_native=.05))
        self.coordinator.motion_identity=('test',1,2)
        self.coordinator.motion_estimates={8:MotionEstimate(('test',1),8,2,100,(2,10),(.05,0),(0,0),pi/2,0,4,9,'constant_velocity',{})}
        parameters=PropulsionParameters(34.1,13.425,1.78,.445,23,11.5,2.5,2.5,2.5,2.5)
        h=EnemyPropulsionHypothesis('full','test/1',2,8,parameters,PropulsionState(20,1.78,4),4,pi/2,0,
            'synthetic ship','state hypothesis',7001)
        dimensions=ShipDimensions(263,8,parameter_id=7001)
        predictions=propulsion_predictions(self.world,8,[h,replace(h,name='equivalent')],dimensions=dimensions,aim_part='upper_belt')
        ref=predictions[0]
        self.ops=[replace(o,aim_height_native=ref.impact_height_native,aim_height_source='synthetic hull',aim_reference_id=ref.impact_reference_id)
                  if o.weapon=='main' and o.target_id==8 else o for o in self.ops]
        self.f['own_ship']['fire_control']['hoop']['hitPos']['y']=ref.impact_height_native
        event=ShotAimEvent(('test',1),1,8,'upper_belt',101,'final_shot_check')
        result=self.prepare(main_aim_event=event,main_ship_dimensions=dimensions,
            main_final_predictions=predictions,final_prediction_spread_m=5)
        dispatch=result['shot_aim_dispatch'];self.assertEqual(dispatch['state'],'single_placement_requested')
        decision=dispatch['camera_command']['decision'];relative=result['main_preparation']['desired_reticle_offset_km']
        self.assertEqual(decision['planned_fire_at_game_clock'],101)
        self.assertEqual(decision['projection_reference_game_clock'],100.1)
        self.assertAlmostEqual(decision['points']['upper_belt'][0],(2+.05*.1+relative[0])/.03)
        self.assertFalse(dispatch['weapon_release_authorized'])
        divergent=propulsion_predictions(self.world,8,[h,replace(h,name='braking',commanded_gear=0)],dimensions=dimensions,aim_part='upper_belt')
        result=self.prepare(main_aim_event=replace(event,sequence=2),main_ship_dimensions=dimensions,
            main_final_predictions=divergent,final_prediction_spread_m=1)
        self.assertEqual(result['main_preparation']['state'],'candidate_predictions_disagree')
        self.assertIsNone(result['shot_aim_dispatch']['camera_command'])
