import unittest
from copy import deepcopy
from wows_autopilot.control_envelope import MotionDeviation,PredictionErrorBounds,TacticalControlEnvelope,StoppingErrorEnvelope,TrajectoryErrorEnvelope,physics_signature,model_source_hashes
from wows_autopilot.path_following import MetricRoute,RouteHelmController
from wows_autopilot.heading_capture import HeadingCaptureController
from wows_autopilot.control_rollout import MotionState,MotionParameters,Controls


class ControlEnvelopeTests(unittest.TestCase):
    def trajectory_fixture(self):
        candidate={'parameters':{}}
        report={'physics_signature':physics_signature(candidate),'model_code_sha256':model_source_hashes(),
                'supported_speed_range_knots':[-.5,18.],'supported_telegraph_states':[0,1,2],
                'bounds':[{'horizon_seconds':t,'error_bounds':{'longitudinal_km':t*.001,'lateral_km':t*.0005,'heading_deg':t*.1,'speed_knots':.8}} for t in (5,10)]}
        return candidate,report

    def test_trajectory_upper_step_coverage_and_immutable_source(self):
        candidate,report=self.trajectory_fixture();bound=TrajectoryErrorEnvelope(report,candidate)
        state=MotionState(0,0,0,17,0,0)
        self.assertAlmostEqual(bound.at(5.01,state).longitudinal_km,.01)
        report['bounds'][1]['error_bounds']['lateral_km']=99
        self.assertAlmostEqual(bound.at(8,state).lateral_km,.005)
        for time in (-1,float('nan'),11):self.assertIsNone(bound.at(time,state))
        self.assertIsNone(bound.at(1,MotionState(0,0,0,30,0,0)))

    def test_trajectory_rejects_invalid_or_shrinking_bounds(self):
        candidate,report=self.trajectory_fixture()
        for value in (-.1,float('nan'),.001):
            bad=deepcopy(report);bad['bounds'][1]['error_bounds']['longitudinal_km']=value
            with self.assertRaises(ValueError):TrajectoryErrorEnvelope(bad,candidate)
        bad=deepcopy(report);bad['bounds'].reverse()
        with self.assertRaises(ValueError):TrajectoryErrorEnvelope(bad,candidate)
        bad=deepcopy(report);del bad['bounds'][0]['error_bounds']['heading_deg']
        with self.assertRaises(ValueError):TrajectoryErrorEnvelope(bad,candidate)

    def test_stopping_bound_is_tied_to_model_and_has_finite_coverage(self):
        candidate={'parameters':{}}
        candidate['control_validation']={'physics_signature':physics_signature(candidate),'model_code_sha256':model_source_hashes(),
            'supported_brake_gears':[0],'stopping_position_bounds':[{'up_to_speed_knots':18,'error_bound_km':.02}]}
        bound=StoppingErrorEnvelope(candidate)
        self.assertEqual(bound(MotionState(0,0,0,17,0,0),0),.02)
        self.assertIsNone(bound(MotionState(0,0,0,30,0,0),0))
        self.assertIsNone(bound(MotionState(0,0,0,17,0,0),-1))
        candidate['parameters']['yaw_tau_s']=1.
        with self.assertRaises(ValueError):StoppingErrorEnvelope(candidate)

    def test_uncertainty_consumes_tactical_margin(self):
        e=TacticalControlEnvelope(MotionDeviation(lateral_km=.05,heading_deg=5),purpose='narrow passage and firing posture')
        result=e.evaluate(MotionDeviation(lateral_km=.04,heading_deg=2),PredictionErrorBounds(MotionDeviation(lateral_km=.02,heading_deg=1),'fixture'))
        self.assertFalse(result['permitted']);self.assertIn('envelope_exceeded:lateral_km',result['reasons'])
        self.assertEqual(e.allowed['lateral_km'],.05)

    def test_heading_wrap_and_missing_evidence(self):
        e=TacticalControlEnvelope(MotionDeviation(heading_deg=5),purpose='heading band')
        self.assertTrue(e.evaluate(MotionDeviation(heading_deg=358),PredictionErrorBounds(MotionDeviation(heading_deg=1),'fixture'))['permitted'])
        self.assertFalse(e.evaluate(MotionDeviation(heading_deg=0),PredictionErrorBounds(MotionDeviation(),'fixture'))['permitted'])

    def test_route_planner_rejects_all_actions_outside_supplied_envelope(self):
        e=TacticalControlEnvelope(MotionDeviation(lateral_km=.05),purpose='declared route corridor')
        bound=PredictionErrorBounds(MotionDeviation(lateral_km=.06),'fixture')
        checker=lambda state,t,along,cross,heading:e.evaluate(MotionDeviation(lateral_km=cross),bound)
        planner=RouteHelmController(MetricRoute([(0,0),(0,3)]),HeadingCaptureController(MotionParameters()),envelope_check=checker)
        result=planner.decide(MotionState(0,0,0,17,0,0),Controls(2,0))
        self.assertTrue(result['no_feasible_trajectory']);self.assertEqual(result['desired'],Controls(0,0))

    def test_braking_does_not_hide_heading_deviation_from_tactical_constraint(self):
        observed=[];e=TacticalControlEnvelope(MotionDeviation(heading_deg=5),purpose='required posture during braking')
        bound=PredictionErrorBounds(MotionDeviation(heading_deg=1),'fixture')
        def checker(state,t,along,cross,heading):
            observed.append(heading);return e.evaluate(MotionDeviation(heading_deg=heading),bound)
        planner=RouteHelmController(MetricRoute([(0,0),(0,2)],smooth_reference=True),HeadingCaptureController(MotionParameters()),envelope_check=checker)
        planner.progress=1.99;planner.stopping=True
        result=planner.decide(MotionState(-.15,1.99,90,8,0,0),Controls(2,0))
        self.assertTrue(observed);self.assertGreater(max(abs(v) for v in observed),80)
        self.assertTrue(result['no_feasible_trajectory'])
