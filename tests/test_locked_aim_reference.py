import unittest
from dataclasses import replace
from math import pi
from types import SimpleNamespace as NS
from wows_autopilot.locked_aim_reference import LockedAimReference
from wows_autopilot.target_motion import MotionEstimate


class LockedAimReferenceTests(unittest.TestCase):
    def setUp(self):
        self.world=NS(source_session='s',battle_serial=1,sequence=10,game_clock=100.,native_unit_km=.03)
        self.motion=MotionEstimate(('s',1),2,10,100.,(0.,10.),(0.,.05),(100.,100.),0.,0.,4.,9,'constant_acceleration',{})
        decision=dict(source_frame=10,target_id=2,issued_at_game_clock=100.,
            relative_offsets_native_ship_axes={'upper_belt':(0.,.3,10.)})
        self.held=LockedAimReference.from_decision(self.world,decision,'upper_belt')

    def test_target_translation_and_rotation_do_not_change_held_lead(self):
        before=self.held.projection(self.world,self.motion,100.,locked_target_id=2,projection_delay=0.)
        self.world.sequence=11;self.world.game_clock=100.5
        motion=replace(self.motion,source_frame=11,observed_at=100.5,position_km=(.1,10.),heading_radians=pi/2)
        after=self.held.projection(self.world,motion,100.5,locked_target_id=2,projection_delay=0.,
            sampled_hoop_native=(.1/.03+10,.3,10/.03))
        self.assertEqual(before['relative_offsets_native_ship_axes'],after['relative_offsets_native_ship_axes'])
        self.assertAlmostEqual(after['points']['upper_belt'][0],.1/.03+10)
        self.assertAlmostEqual(after['points']['upper_belt'][2],10/.03)
        for a,b in zip(after['points']['upper_belt'],after['points']['predicted_hit']):self.assertAlmostEqual(a,b)
        self.assertFalse(after['lead_recomputed'])
        self.assertFalse(after['camera_movement_requested'])

    def test_pose_projection_does_not_use_longitudinal_acceleration(self):
        projected=self.held.projection(self.world,self.motion,100.,locked_target_id=2)
        self.assertAlmostEqual(projected['points']['upper_belt'][0],0.)
        self.assertAlmostEqual(projected['points']['upper_belt'][2],10/.03+10+.005/.03)

    def test_machine_precision_scale_roundoff_is_not_a_map_change(self):
        self.world.native_unit_km=.030000000000000002
        self.held.projection(self.world,self.motion,100.,locked_target_id=2)
        self.world.native_unit_km=.03001
        with self.assertRaisesRegex(ValueError,'scale changed'):
            self.held.projection(self.world,self.motion,100.,locked_target_id=2)

    def test_lock_loss_stale_pose_and_expired_decision_are_rejected(self):
        with self.assertRaisesRegex(ValueError,'same locked target'):
            self.held.projection(self.world,self.motion,100.,locked_target_id=3)
        with self.assertRaisesRegex(ValueError,'current pose'):
            self.held.projection(self.world,replace(self.motion,source_frame=9),100.,locked_target_id=2)
        self.world.game_clock=106.;self.world.sequence=12
        with self.assertRaisesRegex(ValueError,'expired'):
            self.held.projection(self.world,replace(self.motion,source_frame=12,observed_at=106.),106.,locked_target_id=2)


if __name__=='__main__':unittest.main()
