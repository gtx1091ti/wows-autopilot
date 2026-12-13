import unittest
from dataclasses import replace
from math import pi
from types import SimpleNamespace as NS
from wows_autopilot.propulsion import PropulsionParameters,PropulsionState
from wows_autopilot.enemy_propulsion import EnemyPropulsionHypothesis,EnemySteeringHypothesis,rollout
from wows_autopilot.control_rollout import MotionParameters
from wows_autopilot.main_fire_control import propulsion_predictions

class EnemyPropulsionTests(unittest.TestCase):
    def setUp(self):
        self.p=PropulsionParameters(34.1,13.425,1.78,.445,23,11.5,2.5,2.5,2.5,2.5)
        self.h=EnemyPropulsionHypothesis('full','s/1',10,2,self.p,PropulsionState(20,1.78,4),4,pi/2,0,
            'synthetic ship parameters','hypothesized warm engine',7001)
        self.world=NS(source_session='s',battle_serial=1,sequence=10,game_clock=100,
            ships=(NS(own=True,alive=True,entity_id=1,team_id=0),
                   NS(own=False,alive=True,entity_id=2,team_id=1,metric_xz_km=(2,10),parameter_id=7001)))

    def test_unknown_throttle_produces_distinct_bounded_final_shot_paths(self):
        stop=replace(self.h,name='stop',commanded_gear=0)
        paths=propulsion_predictions(self.world,2,[self.h,stop],15)
        self.assertEqual(len(paths),2)
        self.assertGreater(paths[0].path.at(6)[0],paths[1].path.at(6)[0]+.02)
        self.assertEqual(paths[0].source_frame,10)
        for state in rollout((2,10),stop,15)['states']:self.assertGreaterEqual(state[1],0)
        with self.assertRaises(ValueError):propulsion_predictions(self.world,2,[])
        with self.assertRaises(ValueError):propulsion_predictions(self.world,2,[replace(self.h,source_frame=9)])
        with self.assertRaisesRegex(ValueError,'target ship'):propulsion_predictions(self.world,2,[replace(self.h,parameters_ship_id=7002)])

    def test_expiring_boost_retains_momentum_instead_of_clipping_speed(self):
        boosted=replace(self.p,max_forward=40,power_forward=2.2)
        h=replace(self.h,parameters=boosted,state=PropulsionState(40,2.2,4),
            boost_expires_in_s=.2,parameters_after_boost=self.p)
        result=rollout((0,0),h,1)
        after=next(s for s in result['states'] if s[0]>.21)
        self.assertGreater(after[1],self.p.max_forward)
        self.assertLessEqual(after[1],40)
        self.assertLess(result['states'][-1][1],40)
        self.assertFalse(result['weapon_release_authorized'])

    def test_reverse_and_turning_hypotheses_use_signed_integrated_travel(self):
        reverse=replace(self.h,state=PropulsionState(-5,-.445,-1),commanded_gear=-1,heading_radians=0,turn_rate_rad_s=.03)
        result=rollout((0,0),reverse,6)
        x,z=result['path'].at(6)
        self.assertLess(x,0);self.assertLess(z,0)
        with self.assertRaises(ValueError):rollout((0,0),reverse,61)

    def test_rudder_deployment_slows_ship_and_centering_recovers_speed(self):
        steering=EnemySteeringHypothesis(MotionParameters(full_rudder_speed_loss=.25,rudder_rate_per_second=.15,
            km_per_second_per_knot=.0026854),0,((0,2),(25,0)),'synthetic calibrated steering example',7001)
        h=replace(self.h,state=PropulsionState(self.p.max_forward,self.p.power_forward,4),steering=steering)
        result=rollout((0,0),h,60)
        speeds=[s[1] for s in result['states']]
        self.assertLess(min(speeds),self.p.max_forward*.82)
        self.assertGreater(speeds[-1],min(speeds)+3)
        self.assertAlmostEqual(result['steering_states'][-1][1],0)
        self.assertFalse(result['turn_rate_is_constant_hypothesis'])
        self.assertTrue(result['turn_drag_is_approximation'])
        with self.assertRaisesRegex(ValueError,'different ships'):replace(h,steering=replace(steering,parameters_ship_id=7002))
