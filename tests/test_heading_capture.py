from dataclasses import replace
import unittest

from wows_autopilot.control_rollout import MotionParameters,MotionState,Controls
from wows_autopilot.heading_capture import HeadingCaptureController,signed


class HeadingCaptureTests(unittest.TestCase):
    def run_capture(self,speed,gear,delta,*,rate_factor=1.,radius_factor=1.):
        p=MotionParameters(rudder_rate_per_second=.124,yaw_tau=.86,rudder_exponent=1.15)
        controller=HeadingCaptureController(p)
        plant=HeadingCaptureController(replace(p,rudder_rate_per_second=p.rudder_rate_per_second*rate_factor,
                                               turning_radius_km=p.turning_radius_km*radius_factor))
        state=MotionState(0,0,350,speed,0,0,0);applied=Controls(gear,0);controller.set_target(350+delta,350)
        direction=1 if delta>=0 else -1;travel=0.;peak=0.;quiet_since=None;decision=None
        for tick in range(3000):
            now=tick*.1
            if tick%5==0:
                decision=controller.update(state,applied,now)
                wanted=decision['rudder_command']
                if wanted!=applied.rudder:applied=Controls(gear,applied.rudder+(1 if wanted>applied.rudder else -1))
                if decision['settled']:
                    if quiet_since is None:quiet_since=now
                    if now-quiet_since>=2:return controller,state,peak,now
                else:quiet_since=None
            nxt=plant.advance(state,applied,.1);travel+=signed(nxt.heading_deg-state.heading_deg);state=nxt
            peak=max(peak,direction*travel-abs(delta))
        self.fail('heading did not settle: '+str((speed,delta,decision)))

    def test_early_center_captures_multiple_angles_at_different_speeds(self):
        for speed,gear in ((8.44,1),(17.,2),(34.1,4)):
            for delta in (-90.,-30.,15.,60.,120.):
                with self.subTest(speed=speed,delta=delta):
                    controller,state,peak,duration=self.run_capture(speed,gear,delta)
                    self.assertLessEqual(abs(signed(controller.target-state.heading_deg)),1.)
                    self.assertLess(peak,3.)
                    centers=[e for e in controller.transitions if e['phase']=='center']
                    self.assertTrue(centers);self.assertGreater(centers[0]['error_deg']*(1 if delta>0 else -1),0)

    def test_feedback_recovers_small_model_mismatch_without_perpetual_turning(self):
        for rate,radius in ((.95,1.05),(1.05,.95)):
            _,_,peak,duration=self.run_capture(17,2,60,rate_factor=rate,radius_factor=radius)
            self.assertLess(peak,5.);self.assertLess(duration,120)

    def test_reverse_rudder_direction_and_new_target_interrupt(self):
        p=MotionParameters();c=HeadingCaptureController(p);state=MotionState(0,0,0,-10,0,0,0)
        c.set_target(60,0);a=c.update(state,Controls(-1,0),0);self.assertEqual(a['rudder_command'],-2)
        c.set_target(300,0);b=c.update(state,Controls(-1,0),1);self.assertEqual(b['rudder_command'],2)

    def test_half_turn_keeps_requested_direction_across_branch_cut(self):
        for delta in (180.,-180.):
            for speed,gear in ((17.,2),(-10.,-1)):
                c=HeadingCaptureController(MotionParameters());c.set_target(350+delta,350)
                state=MotionState(0,0,350,speed,0,0,0)
                d=c.update(state,Controls(gear,0),0)
                direction=1 if delta>0 else -1
                self.assertEqual(d['phase'],'turn')
                self.assertEqual(d['rudder_command'],2*direction*(1 if speed>0 else -1))
                # An initial contrary rotation increases remaining travel,
                # rather than reversing the requested maneuver.
                d=c.update(replace(state,heading_deg=(350-direction*.2)%360),Controls(gear,0),.5)
                self.assertAlmostEqual(d['error_deg'],direction*180.2)
                self.assertEqual(c.direction,direction)

    def test_half_turn_settles_in_requested_direction(self):
        for delta in (180.,-180.):
            for speed,gear in ((8.44,1),(34.1,4),(-10.,-1)):
                with self.subTest(delta=delta,gear=gear):
                    c,state,peak,duration=self.run_capture(speed,gear,delta)
                    self.assertLessEqual(abs(c.remaining_error),1.)
                    self.assertLess(peak,3.)


if __name__=='__main__':unittest.main()
