import unittest
from types import SimpleNamespace as NS
from math import sin,cos,degrees,radians,hypot
from wows_autopilot.target_motion import TargetMotionEstimator
from wows_autopilot.main_fire_control import motion_prediction
from wows_autopilot.coarse_aim_points import ShipDimensions,predicted_anchors

def world(n,position,yaw=0,width=36):
    own=NS(own=True,team_id=0,entity_id=1,alive=True,map_xy=None,metric_xz_km=(0,0))
    target=NS(own=False,team_id=1,entity_id=2,alive=True,map_xy=(position[0]/width,-position[1]/width),metric_xz_km=position,heading_degrees=yaw)
    return NS(source_session='fixture',battle_serial=1,map_name='fixture',mode='training',sequence=n,game_clock=n*.5,
        map_width_km=width,map_height_km=width,ships=(own,target))

class TargetMotionTests(unittest.TestCase):
    def test_stable_profile_does_not_amplify_alternating_position_noise_into_lead(self):
        baseline=TargetMotionEstimator();stable=TargetMotionEstimator(stable_constant_velocity=True,scoring_horizon=6)
        old_errors=[];new_errors=[]
        for n in range(120):
            t=n*.5;w=world(n,(.05*t+(.002 if n%2 else -.002),10),90)
            a=baseline.update(w).get(2);b=stable.update(w).get(2)
            if n>20:
                old_errors.append(abs(a.displacement(6,'constant_velocity')[0]-.3))
                new_errors.append(abs(b.displacement(6,'constant_velocity')[0]-.3))
        self.assertLess(max(new_errors),max(old_errors)/2)
        self.assertIn(b.selected_model,('constant_velocity','constant_turn'))

    def test_estimate_feeds_fire_prediction_and_future_part_anchors(self):
        estimator=TargetMotionEstimator()
        for n in range(20):
            w=world(n,(0,.03*n*.5),0);estimate=estimator.update(w).get(2)
        prediction=motion_prediction(w,2,estimate)
        self.assertEqual(prediction.source_frame,w.sequence)
        self.assertAlmostEqual(prediction.path.at(6)[1],.03*(w.game_clock+6),places=6)
        anchors=predicted_anchors(ShipDimensions(263,8),estimate,6,.03,1/15)
        self.assertAlmostEqual(anchors['waterline_belt'][2],prediction.path.at(6)[1]/.03,places=6)
        self.assertGreater(anchors['bow'][2],anchors['waterline_belt'][2])

    def test_constant_velocity_and_acceleration_in_game_units(self):
        estimator=TargetMotionEstimator()
        for n in range(20):
            t=n*.5;estimate=estimator.update(world(n,(.02*t,.03*t+.5*.001*t*t)) ).get(2)
        self.assertAlmostEqual(estimate.velocity_km_s[0],.02,places=8)
        self.assertAlmostEqual(estimate.velocity_km_s[1],.03+.001*t,places=8)
        self.assertAlmostEqual(estimate.acceleration_km_s2[1],.001,places=8)
        expected=(.02*(t+6),.03*(t+6)+.5*.001*(t+6)**2)
        predicted=estimate.at(6,'constant_acceleration')
        self.assertLess(hypot(predicted[0]-expected[0],predicted[1]-expected[1]),1e-8)

    def test_wrapped_heading_and_coordinated_turn_prediction(self):
        estimator=TargetMotionEstimator();omega=.04;speed=.05
        for n in range(30):
            t=n*.5;p=(speed/omega*(1-cos(omega*t)),speed/omega*sin(omega*t))
            estimate=estimator.update(world(n,p,(degrees(omega*t)+179)%360)).get(2)
        self.assertAlmostEqual(estimate.turn_rate_rad_s,omega,places=8)
        p=estimate.at(6,'constant_turn');expected=(speed/omega*(1-cos(omega*(t+6))),speed/omega*sin(omega*(t+6)))
        self.assertLess(hypot(p[0]-expected[0],p[1]-expected[1]),.01)

    def test_map_scale_refinement_does_not_create_false_velocity(self):
        estimator=TargetMotionEstimator()
        for n in range(12):
            width=35.9+n*.01
            estimate=estimator.update(world(n,(width*.5,-width*.6),width=width)).get(2)
        self.assertLess(hypot(*estimate.velocity_km_s),1e-10)

    def test_lost_contact_and_observation_gap_require_fresh_history(self):
        estimator=TargetMotionEstimator()
        for n in range(8):estimator.update(world(n,(n*.02,0)))
        missing=world(8,(0,0));missing.ships=missing.ships[:1]
        self.assertEqual(estimator.update(missing),{})
        self.assertEqual(estimator.update(world(9,(1,0))),{})
        for n in range(10,16):estimator.update(world(n,(1,0)))
        self.assertEqual(estimator.update(world(30,(1,0))),{})
        with self.assertRaises(ValueError):estimator.update(world(30,(1,0)))
