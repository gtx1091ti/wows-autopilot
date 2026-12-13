import json,unittest
from dataclasses import replace
from pathlib import Path
from wows_autopilot.control_rollout import Controls,MotionState,MotionParameters
from wows_autopilot.motion_dynamics import ShipMotionModel
from wows_autopilot.braking import braking_trajectory
from wows_autopilot.braking_commitment import BrakingCommitment
from wows_autopilot.control_envelope import MotionDeviation
from wows_autopilot.path_following import MetricRoute,RouteHelmController


class FixtureBounds:
    def __init__(self,report):self.report=report
    def at(self,elapsed,state):
        if not self.report['supported_speed_range_knots'][0]<=state.speed_knots<=self.report['supported_speed_range_knots'][1]:return None
        for row in self.report['bounds']:
            if elapsed<=row['horizon_seconds']:return MotionDeviation(**row['error_bounds'])


class BrakingCommitmentTests(unittest.TestCase):
    def setUp(self):
        self.f=json.loads((Path(__file__).parent/'fixtures/native_shards_brake_commitment.json').read_text())
        f=self.f;self.model=ShipMotionModel(MotionParameters(**f['parameters']),f['kinematics']);self.state=MotionState(**f['state'])
        origin=MotionState(**f['previous_state']);controls=Controls(**f['previous_controls'])
        self.trace=braking_trajectory(self.model,origin,controls,rudder=f['rudder'],rudder_hold_s=f['hold_s'])['trace']
        self.plan=BrakingCommitment(origin,controls,f['previous_game_clock'],self.trace,f['rudder'],f['hold_s'],f['goal'],f['reserve_km'],f['tolerance_km'],f['prior_review']['minimum_clearance_km'])
        self.bounds=FixtureBounds(f['envelope'])

    def follow(self,state=None,clock=None,goal=None,tolerance=None):
        f=self.f
        return self.plan.follow(state or self.state,clock if clock is not None else f['game_clock'],self.bounds,
                                goal if goal is not None else f['goal'],tolerance if tolerance is not None else f['tolerance_km'])

    def test_rejected_native_frame_still_inside_original_plan_envelope(self):
        decision=self.follow();self.assertIsNotNone(decision)
        self.assertEqual(decision['desired'],Controls(0,-2))
        self.assertAlmostEqual(decision['planned_hold_s'],3.4989540996)
        self.assertLessEqual(decision['predicted_stop_error_km']+decision['prediction_error_reserve_km'],.075)
        self.assertEqual(decision['braking_origin']['game_clock'],self.f['previous_game_clock'])
        self.assertLess(abs(decision['commitment_deviation']['longitudinal_km']),.005)

    def test_deviation_changed_goal_and_expired_plan_reject_continuation(self):
        self.assertIsNone(self.follow(replace(self.state,x=self.state.x+.2)))
        self.assertIsNone(self.follow(replace(self.state,heading_deg=self.state.heading_deg+10)))
        self.assertIsNone(self.follow(replace(self.state,x=float('nan'))))
        self.assertIsNone(self.follow(goal=[self.f['goal'][0]+.01,self.f['goal'][1]]))
        self.assertIsNone(self.follow(tolerance=.08))
        self.assertIsNone(self.follow(clock=self.f['previous_game_clock']+self.trace[-1][0]+1))

    def test_command_returns_to_center_at_original_deadline(self):
        t,state=next((t,s) for t,s in self.trace if t>4.)
        decision=self.follow(state,clock=self.f['previous_game_clock']+t)
        self.assertEqual(decision['desired'],Controls(0,0));self.assertEqual(decision['planned_hold_s'],0)

    def test_controller_does_not_abandon_valid_stop_on_recorded_replan_frame(self):
        class OpenWater:
            def __call__(self,state):return 1.
            def with_uncertainty(self,state,bounds):return 1.
        f=self.f;origin=MotionState(**f['previous_state'])
        planner=RouteHelmController(MetricRoute([(origin.x,origin.north),f['goal']]),self.model,gear=3,
            clearance=OpenWater(),trajectory_error_bound=self.bounds,
            stopping_error_bound=lambda state,gear:.055 if gear==0 else None)
        first=planner.decide(origin,Controls(**f['previous_controls']),now=f['previous_game_clock'])
        self.assertTrue(first['stopping']);self.assertFalse(first.get('no_feasible_trajectory'))
        next_decision=planner.decide(self.state,Controls(**f['current']),now=f['game_clock'])
        self.assertFalse(next_decision.get('no_feasible_trajectory'))
        self.assertTrue(next_decision['continued_braking_commitment'])
        self.assertEqual(next_decision['desired'].telegraph,0)


if __name__=='__main__':unittest.main()
