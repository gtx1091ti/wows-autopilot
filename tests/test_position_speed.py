import unittest

import numpy as np

from wows_autopilot.position_speed import PositionSpeed


class PositionSpeedTests(unittest.TestCase):
    def test_contact_velocity_uses_faster_position_vector_even_if_hud_disagrees(self):
        est=PositionSpeed()
        # Four straight samples followed by a sideways slip; HUD is stale.
        points=[(0.,0.),(0.,1.),(0.,2.),(0.,3.),(2.,3.)]
        for i,p in enumerate(points):fitted=est.update(i,p,0.,1.,40.,gear=1)
        speed,slip=est.contact_velocity
        self.assertAlmostEqual(abs(speed),max(abs(fitted),2.))
        self.assertNotEqual(speed,40.)
        self.assertAlmostEqual(slip,-90.)
    def test_obstruction_needs_three_seconds_after_full_fit_and_clears_in_neutral(self):
        est=PositionSpeed()
        for i in range(11):
            est.update(i*.5,(0,0),180,1,0,gear=-1)
            self.assertEqual(est.obstructed,i==10)
        est.update(5.5,(0,0),180,1,0,gear=0)
        self.assertFalse(est.obstructed)
    def test_signed_endpoint_with_jitter_quantization_gap_and_hud_spikes(self):
        scale = .0026854
        for sign in (-1, 1):
            for jitter, gap, quantize in [(1,0,0),(0,1,0),(0,0,1),(1,1,1)]:
                with self.subTest(sign=sign, jitter=jitter, gap=gap, quantize=quantize):
                    t = np.arange(0, 120, .5)
                    if jitter:
                        t[1:] += np.random.default_rng(37021).uniform(-.08,.08,len(t)-1)
                    if gap:
                        t = t[(t < 48) | (t >= 50.5)]
                    expected = sign*(17 + 6*np.sin(t/12))
                    positions = sign*scale*(17*t + 72*(1-np.cos(t/12)))
                    if quantize:
                        positions = np.round(positions,3)
                    estimator = PositionSpeed()
                    for i,(clock,pos,true_speed) in enumerate(zip(t,positions,expected)):
                        hud = true_speed + (7 if i and (i%11==0 or clock-t[i-1]>1) else 0)
                        estimate = estimator.update(clock,(0,pos),0,scale,hud)
                        if estimator.n_points==1:
                            self.assertEqual(estimate,hud)
                            self.assertEqual(estimator.speed_source,'hud_provisional')
                        else:
                            self.assertLessEqual(abs(estimate-true_speed),1)

    def test_warmup_and_gap_keep_signed_safety_speed(self):
        from wows_autopilot.control_rollout import MotionState
        estimator=PositionSpeed()
        for i,t in enumerate((0,.5,1,1.5,2,3.5,5.01)):
            speed=estimator.update(t,(0,-t*8),0,1,-20)
            state=MotionState(0,0,0,speed,0,0,speed_source=estimator.speed_source,n_points=estimator.n_points)
            self.assertEqual(state.n_points,(1,2,3,4,5,5,1)[i])
            self.assertEqual(state.speed_source,('hud_provisional','short_fit','short_fit','short_fit','five_point','five_point','hud_provisional')[i])
            self.assertAlmostEqual(state.clearance_speed(-20),-8 if state.n_points==5 else -20)
