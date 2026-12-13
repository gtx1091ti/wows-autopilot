import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1])) # stage package first
from wows_autopilot.control_rollout import Controls,MotionState,ControlRolloutPlanner
from wows_autopilot.engagement import defensive_orientations,evaluate_trajectory
from math import hypot

class EngagementDesignTests(unittest.TestCase):
    def test_crossfire_reports_empty_heading_intersection(self):
        contacts=[{'kind':'Battleship','x':8,'north':0},{'kind':'Battleship','x':0,'north':8}]
        self.assertEqual(defensive_orientations(MotionState(0,0,45,0,0,0),contacts),[])

    def test_unavoidable_collision_does_not_reward_accelerating_to_goal(self):
        d=ControlRolloutPlanner().decide(MotionState(0,0,0,25,0,0),Controls(3,0),(0,10),
                                        blocked=lambda x,n:hypot(x,n)>.1)
        self.assertEqual(d['outcome'],'no_admissible_candidate')
        # WP8 (user rule 2026-12-07): at speed the emergency response is a full-rudder escape
        # turn holding the current gear or reducing to half speed -- never accelerating.
        self.assertEqual(d['tactical_mode'],'emergency_escape_turn')
        self.assertLessEqual(d['control']['telegraph'],3)
        self.assertEqual(abs(d['control']['rudder']),2)
        self.assertLess(d['physical_prediction_valid_until_seconds'],30)

    def test_unknown_line_of_fire_does_not_earn_output_credit(self):
        class FullArc:
            def at(self,angle):return {'main':1,'secondary':1}
        c={'id':'a','kind':'Battleship','x':5,'north':8,'line_of_fire_known_clear':None}
        e=evaluate_trajectory([(1,MotionState(0,0,0,0,0,0))],[c],FullArc())
        self.assertEqual(e['secondary_nominal_access_fraction'],0)
