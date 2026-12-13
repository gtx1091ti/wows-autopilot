import unittest
from math import sin,cos
from dataclasses import replace
from types import SimpleNamespace as NS
from wows_autopilot.shot_aim_event import ShotAimEvent,ShotAimDispatcher
from wows_autopilot.target_motion import MotionEstimate
from wows_autopilot.coarse_aim_points import ShipDimensions

class ShotAimEventTests(unittest.TestCase):
    def setUp(self):
        self.world=NS(source_session='s',battle_serial=1,sequence=10,game_clock=100.,native_unit_km=.03)
        self.motion=MotionEstimate(('s',1),2,10,100,(0,10),(.05,0),(0,0),0,0,4,9,'constant_velocity',{})
        self.event=ShotAimEvent(('s',1),1,2,'upper_belt',101.)
        self.gate=ShotAimDispatcher();self.dims=ShipDimensions(263,8)

    def call(self,event=None,**kwargs):
        return self.gate.prepare(event or self.event,self.world,self.motion,self.dims,100.,
            locked_target_id=kwargs.get('locked_target_id',2),flight_time=kwargs.get('flight_time',6),flight_time_source_frame=10)

    def test_fast_prediction_updates_do_not_reissue_but_explicit_revision_can(self):
        first=self.call();self.assertEqual(first['state'],'single_placement_requested')
        self.motion=replace(self.motion,velocity_km_s=(.1,0))
        for flight in (7,8,6):
            result=self.call(flight_time=flight)
            self.assertEqual(result['state'],'hold_existing_aim');self.assertIsNone(result['camera_command'])
        revised=self.call(replace(self.event,sequence=2,reason='revise_shot'))
        self.assertEqual(revised['state'],'single_placement_requested')
        self.assertFalse(revised['camera_command']['automatic_per_frame_retargeting'])
        self.assertEqual(self.call()['state'],'hold_existing_aim')

    def test_relative_preaim_refresh_waits_for_cadence_and_completed_motion(self):
        self.call()
        self.world.sequence=11;self.world.game_clock=100.8
        self.motion=replace(self.motion,source_frame=11,observed_at=100.8,position_km=(.04,10),velocity_km_s=(.1,0))
        def refresh(now,moving=False):
            return self.gate.prepare(self.event,self.world,self.motion,self.dims,now,locked_target_id=2,
                flight_time=6,flight_time_source_frame=11,movement_in_progress=moving)
        self.assertEqual(refresh(100.8,True)['state'],'wait_for_current_camera_movement')
        result=refresh(100.80001)
        self.assertEqual(result['state'],'single_placement_requested')
        self.assertEqual(result['camera_command']['aim_revision'],1)
        self.assertEqual(refresh(100.85)['state'],'hold_existing_aim')

    def test_translation_alone_does_not_trigger_cadenced_mouse_movement(self):
        self.call()
        self.world.sequence=11;self.world.game_clock=100.8
        self.motion=replace(self.motion,source_frame=11,observed_at=100.8,position_km=(.04,10))
        result=self.gate.prepare(self.event,self.world,self.motion,self.dims,100.80001,locked_target_id=2,
            flight_time=6,flight_time_source_frame=11)
        self.assertEqual(result['state'],'relative_aim_change_inside_deadband')
        self.assertIsNone(result['camera_command'])

    def test_far_future_loading_does_not_move_camera_or_consume_event(self):
        self.assertEqual(self.call(replace(self.event,fire_at_game_clock=110))['state'],'prediction_only_until_preparation_window')
        self.assertEqual(self.gate.last_issued_sequence,-1)
        self.assertEqual(self.call()['state'],'single_placement_requested')

    def test_missing_lock_or_flight_time_cannot_emit_or_consume_event(self):
        self.assertEqual(self.call(locked_target_id=None)['state'],'waiting_for_matching_target_lock')
        self.assertEqual(self.call(flight_time=None)['state'],'waiting_for_flight_time')
        self.assertEqual(self.gate.last_issued_sequence,-1)
        self.assertFalse(self.call()['weapon_release_authorized'])

    def test_missed_fire_time_and_wrong_battle_require_new_decision(self):
        self.assertEqual(self.call(replace(self.event,fire_at_game_clock=99))['state'],'fire_time_requires_new_decision')
        self.assertEqual(self.call(replace(self.event,context=('old',1)))['state'],'event_context_mismatch')

    def test_final_check_never_falls_back_to_simple_preaim_without_candidates(self):
        result=self.call(replace(self.event,reason='final_shot_check'))
        self.assertEqual(result['state'],'waiting_for_final_motion_candidates')
        self.assertIsNone(result['camera_command'])

    def test_uniform_turn_does_not_reissue_an_unchanged_ship_relative_lead(self):
        self.motion=replace(self.motion,velocity_km_s=(0,.05),turn_rate_rad_s=.1,selected_model='constant_turn')
        first=self.call();self.assertIsNotNone(first['camera_command'])
        self.world.sequence=11;self.world.game_clock=100.8
        self.motion=replace(self.motion,source_frame=11,observed_at=100.8,
            position_km=(.5*(1-cos(.08)),10+.5*sin(.08)),
            velocity_km_s=(.05*sin(.08),.05*cos(.08)),heading_radians=.08)
        result=self.gate.prepare(self.event,self.world,self.motion,self.dims,100.80001,locked_target_id=2,
            flight_time=6,flight_time_source_frame=11)
        self.assertEqual(result['state'],'relative_aim_change_inside_deadband')
        self.assertIsNone(result['camera_command'])
