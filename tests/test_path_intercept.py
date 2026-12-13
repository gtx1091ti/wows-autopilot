import unittest
from wows_autopilot.path_intercept import TargetPath,intercept_path,summarize_aim_region
from wows_autopilot.ballistics import intercept_constant_speed_at_release

class PathInterceptTests(unittest.TestCase):
    def test_linear_path_matches_independent_quadratic_solution(self):
        p=TargetPath([(0,0,5),(100,3,5)])
        solved=intercept_path((0,0),p,lambda r:r/.1,10)
        reference=intercept_constant_speed_at_release((0,0),(0,5),(.03,0),.1,10)
        self.assertAlmostEqual(solved['flight_time_game_seconds'],reference['flight_time_game_seconds'],places=4)

    def test_direction_change_changes_intercept(self):
        turned=TargetPath([(0,0,5),(10,.3,5),(100,.3,2.3)])
        linear=TargetPath([(0,0,5),(100,3,5)])
        a=intercept_path((0,0),turned,lambda r:r/.1,10)
        b=intercept_path((0,0),linear,lambda r:r/.1,10)
        self.assertLess(a['flight_time_game_seconds'],b['flight_time_game_seconds'])
        self.assertLess(a['aim_point_km'][0],b['aim_point_km'][0])

    def test_insufficient_path_horizon_is_not_extrapolated(self):
        self.assertIsNone(intercept_path((0,0),TargetPath([(0,0,5),(1,0,5)]),lambda r:r/.1,10))

    def test_aim_region_is_not_a_hit_probability(self):
        r=summarize_aim_region([{'solution':{'aim_point_km':(0,0),'flight_time_game_seconds':5}},
                               {'solution':{'aim_point_km':(.1,0),'flight_time_game_seconds':5.1}}])
        self.assertEqual(r['aim_region_diameter_m'],100)
        self.assertFalse(r['is_statistical_confidence_interval'])
