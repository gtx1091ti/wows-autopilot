import math,unittest
from wows_autopilot.stationary_aim_trial import LandingPointServo,StationaryEvidence


class LandingServoTests(unittest.TestCase):
    def test_feedback_converges_with_two_unknown_zoom_sensitivities(self):
        for yaw_sensitivity,range_sensitivity in ((.00025,-.012),(.0006,-.03)):
            servo=LandingPointServo();yaw=.04;radius=10.;target=(0.,14.)
            for n in range(180):
                hit=(radius*math.sin(yaw),radius*math.cos(yaw))
                result=servo.update(context='trial',sequence=n,clock=n*.5,target_id=1,
                    target_km=target,gun_km=(0,0),hit_km=hit,camera_yaw=yaw,binocular=True)
                if result['action']:
                    dx,dy=result['action']['delta'];yaw+=dx*yaw_sensitivity;radius+=dy*range_sensitivity
                if result['state']=='converged':break
            self.assertEqual(result['state'],'converged',result)
            self.assertLessEqual(result['residual_m'],18)

    def test_no_response_stops_instead_of_spamming_inputs(self):
        servo=LandingPointServo();actions=0
        for n in range(100):
            r=servo.update(context='t',sequence=n,clock=n*.5,target_id=1,target_km=(0,14),
                gun_km=(0,0),hit_km=(1,10),camera_yaw=.1,binocular=True)
            actions+=bool(r['action'])
        self.assertLessEqual(actions,12)
        self.assertEqual(r['state'],'not_converging')

    def test_moving_contact_and_observation_gap_do_not_count_as_stationary(self):
        evidence=StationaryEvidence()
        for n in range(20):self.assertIsNone(evidence.update('a',n*.5,(n*.03,0)))
        self.assertIsNone(evidence.update('a',30,(0,0)))
        for n in range(1,12):r=evidence.update('a',30+n*.5,(0,0))
        self.assertEqual(r,(0,0))
