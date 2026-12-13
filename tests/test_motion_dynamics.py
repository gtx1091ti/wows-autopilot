import unittest
from wows_autopilot.control_rollout import MotionParameters,MotionState,Controls,ControlRolloutPlanner
from wows_autopilot.heading_capture import HeadingCaptureController
from wows_autopilot.motion_dynamics import ShipMotionModel


class SharedDynamicsTests(unittest.TestCase):
    def test_heading_target_does_not_change_physics(self):
        p=MotionParameters();model=ShipMotionModel(p);controller=HeadingCaptureController(p)
        state=MotionState(0,0,30,17,.5,1.);controls=Controls(2,1)
        expected=model.advance(state,controls,.5)
        for target in (0,90,270):
            controller.set_target(target,state.heading_deg)
            self.assertEqual(controller.advance(state,controls,.5),expected)

    def test_profile_terms_are_not_mutated_by_callers(self):
        k={'turning_radius_km':1.};model=ShipMotionModel(MotionParameters(),k);k['turning_radius_km']=2.
        self.assertEqual(model.kinematics['turning_radius_km'],1.)
        with self.assertRaises(TypeError):model.kinematics['turning_radius_km']=3.

    def test_tactical_planner_uses_same_motion_model_with_and_without_cache(self):
        model=ShipMotionModel(MotionParameters(),{'turning_radius_km':1.2})
        start=MotionState(0,0,0,17,0,0)
        a=ControlRolloutPlanner(dynamics=model).decide(start,Controls(2,0),(3,10))
        b=ControlRolloutPlanner(dynamics=model,cache_motion=False).decide(start,Controls(2,0),(3,10))
        self.assertTrue(a.pop('planning_work')['shared_motion_model']);b.pop('planning_work')
        self.assertEqual(a,b)
