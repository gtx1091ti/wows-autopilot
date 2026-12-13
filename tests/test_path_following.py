from types import SimpleNamespace
import unittest
import numpy as np
from wows_autopilot.path_following import MetricRoute,RouteHelmController
from wows_autopilot.hull_clearance import RasterHullClearance
from wows_autopilot.control_rollout import Controls,MotionState,MotionParameters
from wows_autopilot.heading_capture import HeadingCaptureController
from wows_autopilot.control_envelope import MotionDeviation


class RouteGeometryTests(unittest.TestCase):
    def test_progress_window_does_not_jump_across_return_leg(self):
        route=MetricRoute([(0,0),(0,3),(.2,3),(.2,0)])
        p,error,_=route.project(.19,.5,0,2)
        self.assertAlmostEqual(p,.5);self.assertAlmostEqual(error,.19)
        self.assertTrue(np.allclose(route.point(3.1),[.1,3]))

    def test_whole_hull_blocks_bow_overlap_even_if_center_is_water(self):
        mask=np.zeros((200,200),dtype=bool);mask[94,100]=True
        hull=RasterHullClearance(mask,10,10,length_km=.6,beam_km=.06,safety_km=0,sweep_allowance_km=0)
        self.assertLess(hull(SimpleNamespace(x=0,north=0,heading_deg=0)),0)
        self.assertGreater(hull(SimpleNamespace(x=0,north=0,heading_deg=90)),0)

    def test_edges_are_not_assumed_water(self):
        hull=RasterHullClearance(np.zeros((200,200),dtype=bool),10,10,length_km=.6,beam_km=.06)
        self.assertLess(hull(SimpleNamespace(x=4.9,north=0,heading_deg=90)),0)

    def test_directional_uncertainty_does_not_become_an_isotropic_radius(self):
        mask=np.zeros((200,200),dtype=bool);mask[:,104:]=True
        hull=RasterHullClearance(mask,10,10,length_km=.6,beam_km=.06,safety_km=0,sweep_allowance_km=0,resolution_factor=4)
        state=SimpleNamespace(x=0,north=0,heading_deg=0);base=hull(state)
        along=hull.with_uncertainty(state,MotionDeviation(longitudinal_km=.5,lateral_km=0,heading_deg=0,speed_knots=0))
        side=hull.with_uncertainty(state,MotionDeviation(longitudinal_km=0,lateral_km=.15,heading_deg=0,speed_knots=0))
        self.assertLess(base-along,.03);self.assertGreater(base-side,.14)

    def test_confirmed_stop_accepts_bounded_native_drift_inside_goal(self):
        route=MetricRoute([(0,0),(0,2)]);planner=RouteHelmController(route,HeadingCaptureController(MotionParameters()))
        planner.progress=1.95;planner.stopping=True
        state=MotionState(0,1.95,0,.134,0,0,0)
        decision=planner.decide(state,Controls(0,0),stationary_observed=True)
        self.assertTrue(decision['complete']);self.assertLess(decision['endpoint_error_km'],.075)

    def test_short_stop_does_not_widen_arrival_tolerance(self):
        route=MetricRoute([(0,0),(0,2)]);planner=RouteHelmController(route,HeadingCaptureController(MotionParameters()),allow_terminal_recovery=True)
        planner.progress=1.88;planner.stopping=True
        decision=planner.decide(MotionState(0,1.88,0,0,0,0,0),Controls(0,0),stationary_observed=True)
        self.assertFalse(decision['complete']);self.assertEqual(decision['desired'].telegraph,1)

    def test_negative_native_drift_cannot_reopen_steering_while_confirming_stop(self):
        route=MetricRoute([(0,0),(0,2)]);planner=RouteHelmController(route,HeadingCaptureController(MotionParameters()))
        planner.progress=2.;planner.stopping=True
        state=MotionState(.03,2.03,208,-.133,0,0,0)
        for tick in range(6):
            decision=planner.decide(state,Controls(0,0),now=tick*.5,stationary_observed=tick>=4)
            self.assertEqual(decision['desired'],Controls(0,0))
            self.assertEqual(decision['complete'],tick>=4)

    def test_aligned_overshoot_selects_bounded_reverse_correction(self):
        route=MetricRoute([(0,0),(0,2)]);planner=RouteHelmController(route,HeadingCaptureController(MotionParameters()),allow_terminal_recovery=True)
        planner.progress=2.;planner.stopping=True
        decision=planner.decide(MotionState(.006,2.118,344,0,0,0,0),Controls(0,0),stationary_observed=True)
        self.assertFalse(decision['complete']);self.assertEqual(decision['desired'].telegraph,-1)

    def test_normal_precision_test_never_hides_overshoot_with_a_second_move(self):
        route=MetricRoute([(0,0),(0,2)]);planner=RouteHelmController(route,HeadingCaptureController(MotionParameters()))
        planner.progress=2.;planner.stopping=True
        decision=planner.decide(MotionState(0,2.118,0,0,0,0,0),Controls(0,0),stationary_observed=True)
        self.assertFalse(decision['complete']);self.assertFalse(decision['normal_precision_pass'])
        self.assertEqual(decision['desired'],Controls(0,0));self.assertFalse(planner.recovery_used)
