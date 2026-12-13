import unittest
from math import sin,radians,sqrt,hypot
from wows_autopilot.ballistics import Shell,simulate,intercept_constant_speed,intercept_shell
from wows_autopilot.ballistics import intercept_constant_speed_at_release,release_geometry

class BallisticsTests(unittest.TestCase):
    def test_vacuum_trajectory_matches_analytic_solution(self):
        shell=Shell(500,100,.2,0);r=simulate(shell,10,dt=.02)
        self.assertAlmostEqual(r['physical_time_s'],2*500*sin(radians(10))/9.8,places=4)
        self.assertAlmostEqual(r['range_m'],500**2*sin(radians(20))/9.8,delta=.1)

    def test_drag_reduces_range_and_impact_speed(self):
        vacuum=simulate(Shell(500,100,.2,0),10)
        drag=simulate(Shell(500,100,.2,.3),10)
        self.assertLess(drag['range_m'],vacuum['range_m']);self.assertLess(drag['impact_speed_m_s'],500)

    def test_crossing_torpedo_solution_matches_geometry(self):
        r=intercept_constant_speed((0,0),(0,5),(.05,0),.1,10)
        self.assertAlmostEqual(r['flight_time_game_seconds'],5/sqrt(.1**2-.05**2))
        self.assertAlmostEqual(hypot(*r['aim_point_km']),r['projectile_distance_km'])
        self.assertIsNone(intercept_constant_speed((0,0),(0,5),(.05,0),.1,5.5))

    def test_equal_speed_receding_is_unreachable_but_approaching_is_not(self):
        self.assertIsNone(intercept_constant_speed((0,0),(0,5),(0,.1),.1,20))
        self.assertAlmostEqual(intercept_constant_speed((0,0),(0,5),(0,-.1),.1,20)['flight_time_game_seconds'],25)

    def test_launch_delay_moves_both_ships_before_release(self):
        class FixedFlight:
            time_multiplier=1
            def at(self,r):return {'flight_time_game_seconds':5,'elevation_degrees':0,'impact_speed_m_s':1000}
        r=intercept_shell((0,0),(0,10),(.05,0),FixedFlight(),20,launch_delay_s=1,own_velocity=(.02,0))
        self.assertEqual(r['launch_point_km'],(.02,0));self.assertAlmostEqual(r['aim_point_km'][0],.3,delta=1e-5)
        self.assertFalse(r['weapon_release_authorized'])

    def test_target_can_enter_range_before_intercept(self):
        class FixedFlight:
            time_multiplier=1
            def at(self,r):return {'flight_time_game_seconds':5,'elevation_degrees':0,'impact_speed_m_s':1000}
        r=intercept_shell((0,0),(0,20.2),(0,-.1),FixedFlight(),20)
        self.assertIsNotNone(r)
        self.assertLess(r['range_km'],20)

    def test_own_speed_does_not_affect_a_shot_released_now(self):
        a=intercept_constant_speed((0,0),(0,5),(.03,0),.1,10,own_velocity=(.08,.04))
        b=intercept_constant_speed((0,0),(0,5),(.03,0),.1,10,own_velocity=(-.04,-.08))
        self.assertEqual(a,b)

    def test_delayed_wrapper_matches_explicit_release_geometry(self):
        origin,target=release_geometry((0,0),(0,5),(.03,0),2,(.04,0))
        a=intercept_constant_speed_at_release(origin,target,(.03,0),.1,10)
        b=intercept_constant_speed((0,0),(0,5),(.03,0),.1,10,2,(.04,0))
        self.assertEqual(a['aim_point_km'],b['aim_point_km'])
        self.assertAlmostEqual(a['impact_after_seconds']+2,b['impact_after_seconds'])
