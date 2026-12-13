import unittest
from wows_autopilot.control_rollout import Controls,MotionState,MotionParameters,step,rollout,ControlRolloutPlanner

class RolloutTests(unittest.TestCase):
    def test_exact_cache_keeps_full_decision_and_does_not_survive_replanning(self):
        from dataclasses import replace
        from wows_autopilot.propulsion import PropulsionParameters
        params=MotionParameters(propulsion=PropulsionParameters(34.1,13.425,1.78,.445,11.5,5.75,2.5,2.5,6,6))
        cached=ControlRolloutPlanner(params);reference=ControlRolloutPlanner(params,cache_motion=False)
        for speed,heading,power in ((17,0,.5),(24,90,1),(3,180,-.2)):
            initial=MotionState(0,0,heading,speed,.2,.4,power,2,False)
            a=cached.decide(initial,Controls(2,0),(0,10));b=reference.decide(initial,Controls(2,0),(0,10))
            work=a.pop('planning_work');b.pop('planning_work')
            self.assertEqual(a,b)
            self.assertGreater(work['motion_cache']['misses'],0)
            self.assertGreater(work['motion_cache']['hits'],0)
        # Changing the formula between decisions cannot reuse a prior result.
        changed=replace(params,full_rudder_speed_loss=.2)
        cached.parameters=changed;reference.parameters=changed
        a=cached.decide(initial,Controls(2,0),(0,10));b=reference.decide(initial,Controls(2,0),(0,10))
        a.pop('planning_work');b.pop('planning_work');self.assertEqual(a,b)

    def test_stop_command_preserves_momentum(self):
        state=MotionState(0,0,0,34,0,0)
        after=step(state,Controls(0,0),MotionParameters(),1)
        self.assertGreater(after.speed_knots,0)
        self.assertGreater(after.north,0)

    def test_rudder_does_not_jump_to_command_and_turn_has_lag(self):
        state=MotionState(0,0,0,20,0,0)
        after=step(state,Controls(2,2),MotionParameters(),.25)
        self.assertGreater(after.rudder_fraction,0)
        self.assertLess(after.rudder_fraction,1)
        self.assertGreater(after.heading_deg,0)
        self.assertLess(after.yaw_rate_deg_s,1)

    def test_center_rudder_does_not_instantly_cancel_rotation(self):
        state=MotionState(0,0,0,20,.5,2)
        after=step(state,Controls(2,0),MotionParameters(),.25)
        self.assertGreater(after.yaw_rate_deg_s,0)

    def test_planner_outputs_controls_not_route_points(self):
        decision=ControlRolloutPlanner().decide(MotionState(0,0,0,0,0,0),Controls(0,0),(0,10))
        self.assertEqual(decision['candidate_count'],60)
        self.assertIn('telegraph',decision['control'])
        self.assertNotIn('waypoints',decision)
        self.assertFalse(decision['execute'])

    def test_collision_constrains_forward_acceleration(self):
        decision=ControlRolloutPlanner().decide(MotionState(0,0,0,0,0,0),Controls(0,0),(0,10),
                                                blocked=lambda x,n:n>.1)
        self.assertEqual(decision['score'][0],0)

    def test_full_telegraph_acceleration_respects_measured_rate(self):
        params=MotionParameters(acceleration_limit_knots_s=1.2)
        after=step(MotionState(0,0,0,0,0,0),Controls(4,0),params,1)
        self.assertLessEqual(after.speed_knots,1.2)

    def test_rollout_accounts_for_feedback_input_transitions(self):
        start=MotionState(0,0,0,0,0,0);program=[(Controls(4,2),2)]
        delayed=rollout(start,program,MotionParameters(),initial_controls=Controls(0,0))
        instant=rollout(start,program,MotionParameters())
        self.assertEqual(delayed[0][1].speed_knots,0)
        self.assertEqual(delayed[-1][1].rudder_fraction,0)
        self.assertLess(delayed[-1][1].north,instant[-1][1].north)

    def test_turning_limits_maximum_without_reducing_quarter_speed(self):
        params=MotionParameters(full_rudder_speed_loss=.25)
        slow=step(MotionState(0,0,0,8.44,1,0),Controls(1,2),params,1)
        fast=step(MotionState(0,0,0,34.1,1,0),Controls(4,2),params,1)
        self.assertAlmostEqual(slow.speed_knots,8.44)
        self.assertLess(fast.speed_knots,34.1)

    def test_course_lags_during_turn_and_stationary_hull_does_not_drift(self):
        params=MotionParameters(course_lag_seconds=2)
        turning=step(MotionState(0,0,0,25,1,4),Controls(4,2),params,.25)
        self.assertLess(turning.x,0)
        stopped=step(MotionState(0,0,0,0,0,0),Controls(0,0),params,1)
        self.assertEqual((stopped.x,stopped.north,stopped.speed_knots),(0,0,0))
