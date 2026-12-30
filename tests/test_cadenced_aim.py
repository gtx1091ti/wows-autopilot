import unittest
from wows_autopilot.cadenced_aim import CadencedAim, vertical_prior_factor

class CadencedAimTests(unittest.TestCase):
    def test_close_moving_error_is_intercepted_without_relaxing_four_pixels(self):
        for speed in [80.,-80.,0.]:
            c=CadencedAim()
            commands=[(-1.,0)]
            for i in range(480):
                t=i/240
                if i%8==0:
                    capture=t-.02
                    before=next(q for at,q in reversed(commands) if at<=capture)
                    error=40+speed*capture-before*c.reference_scale[0]
                    c.observe('target',i,(error,0.),capture,t,54.,close_final=True)
                    if c.state=='holding' and abs(error)<=4 and capture-commands[-1][0]>=.03:
                        break
                delta=c.step(t)
                if delta:
                    c.committed(delta,t)
                    commands.append((t,commands[-1][1]+delta[0]))
            else:self.fail('near alignment never reached')
            self.assertEqual(c.tolerance,4)
            c.observe('different-target',i+1,(0.,0.),t,t,54.,close_final=True)
            self.assertFalse(c.close_drift)

    def test_close_final_never_cancels_for_a_pre_packet_projection(self):
        c=CadencedAim()
        c.observe('a',1,(140.,0.),0.,0.,close_final=True)
        move=c.step(.1)
        self.assertIsNotNone(move)
        c.committed(move,.1)
        c.observe('a',2,(0.,0.),.09,.11,close_final=True)
        self.assertEqual(c.state,'moving')
        c.observe('a',3,(2.,0.),.12,.13,close_final=True)
        self.assertEqual(c.state,'holding')
        self.assertIsNone(c.step(.15))

    def test_close_final_can_review_again_without_waiting_for_normal_preaim(self):
        c=CadencedAim()
        c.observe('a',1,(0.,0.),0.,0.,close_final=True)
        c.observe('a',2,(120.,0.),.12,.12,close_final=True)
        self.assertEqual(c.state,'moving')
        self.assertEqual(c.decision_times,[.12])
        c.observe('a',3,(120.,0.),.2,.2,close_final=True)
        self.assertEqual(c.state,'moving')
        self.assertEqual(c.decision_times,[.12])

    def test_observations_cannot_revise_active_stroke_and_followups_are_low_rate(self):
        controller=CadencedAim();controller.observe('target',1,(126.28,0),0,0)
        start=controller.trajectory.started;endpoint=controller.trajectory.goal
        packets=[]
        for n in range(1,400):
            now=n/120
            if n%12==0:
                was_moving=controller.state=='moving';old_start=controller.trajectory.started;old_goal=controller.trajectory.goal
                controller.observe('target',n+1,(100 if n%24 else -100,20),now,now)
                if was_moving:
                    self.assertEqual(controller.trajectory.started,old_start)
                    self.assertEqual(controller.trajectory.goal,old_goal)
            delta=controller.step(now)
            if delta:controller.committed(delta,now);packets.append(now)
        self.assertGreater(len(controller.decision_times),2)
        self.assertTrue(all(b-a>=.8-1e-9 for a,b in zip(controller.decision_times,controller.decision_times[1:])))
        self.assertGreater(len(packets),50)

    def test_deadband_holds_and_target_change_discards_old_trajectory(self):
        controller=CadencedAim()
        self.assertEqual(controller.observe('a',1,(1,1),0,0)['state'],'inside_deadband')
        self.assertIsNone(controller.step(.5))
        self.assertEqual(controller.observe('a',2,(100,0),.3,.3)['state'],'native_lock_hold')
        controller.observe('b',3,(100,0),.4,.4)
        self.assertIsNotNone(controller.step(.5))
        controller.halt();self.assertIsNone(controller.step(.6))

    def test_long_stroke_is_not_restarted_at_refresh_deadline(self):
        controller=CadencedAim();controller.observe('target',1,(2525.6,0),0,0)
        for n in range(1,241):
            now=n/120
            if n%30==0:controller.observe('target',n+1,(-1000,0),now,now)
            delta=controller.step(now)
            if delta:controller.committed(delta,now)
        self.assertEqual(controller.decision_times,[0])


class VerticalResponseTests(unittest.TestCase):
    # Live battle 3: at ~135 native the scope's vertical response was ~0.9 px/count against the 0.418
    # reference; loop gain >2 produced a growing +/-30..100 px vertical limit cycle.
    def closed_loop(self,range_native,true_gain,seconds=8.,error=(0.,60.)):
        controller=CadencedAim();controller.reference_scale=(1.0103,.4184);controller.trajectory.scale=controller.reference_scale
        sent=[0,0];history=[];sequence=0
        for n in range(int(seconds*120)):
            now=n/120
            if n%12==0:
                sequence+=1
                current=(error[0]-sent[0]*1.0103,error[1]-sent[1]*true_gain)
                history.append(current[1])
                controller.observe('t',sequence,current,now,now,range_native=range_native)
            delta=controller.step(now)
            if delta:controller.committed(delta,now);sent[0]+=delta[0];sent[1]+=delta[1]
        return history,controller

    def test_close_range_vertical_loop_converges_without_limit_cycle(self):
        history,controller=self.closed_loop(135.,.9)
        self.assertLess(max(abs(v) for v in history[-20:]),4.)
        # Never swings past the reversed initial error (the old fixed gain did, growing each stroke).
        self.assertGreater(min(history),-15.)

    def test_measured_ratio_corrects_a_biased_prior(self):
        # True response 25% above the range prior: completed strokes measure it and later strokes use it.
        prior=.4184*vertical_prior_factor(250.)
        history,controller=self.closed_loop(250.,prior*1.25,seconds=12.,error=(0.,80.))
        self.assertLess(abs(history[-1]),4.)
        self.assertTrue(controller.vertical_ratios)
        self.assertAlmostEqual(controller.vertical_ratio(),1.25,delta=.2)

    def test_old_fixed_gain_would_limit_cycle(self):
        # Guard on the test plant itself: with the prior disabled the same loop diverges.
        from unittest.mock import patch
        with patch('wows_autopilot.cadenced_aim.vertical_prior_factor',return_value=1.), \
             patch('wows_autopilot.cadenced_aim.VERTICAL_RATIO_LIMITS',(1.,1.)):
            history,_=self.closed_loop(135.,.9)
        self.assertGreater(max(abs(v) for v in history[-20:]),30.)

    def test_unknown_range_keeps_reference_gain(self):
        self.assertEqual(vertical_prior_factor(None),1.)
        self.assertAlmostEqual(vertical_prior_factor(445.),1.)
        self.assertEqual(vertical_prior_factor(10.),2.6)

class CloseVerticalCalibrationTests(unittest.TestCase):
    """Reproduce the response seen in the last Montana pass without OS input."""
    def follow(self,*,gain=2.09,range_native=42.,drift=0.,delay=.02,age=.008,
               period=12,error=-77.,ratio=.72647):
        c=CadencedAim()
        c.vertical_ratios.extend([ratio]*5)
        history=[(-1.,0)]
        corrections=[]
        for n in range(4*240):
            now=n/240
            if n%period==0:
                at=now-age
                sent=next(k for t,k in reversed(history) if t<=at-delay)
                dy=error+drift*at-gain*sent
                old_goal=c.trajectory.goal
                action=c.observe(('ship','final','hull'),n,(0.,dy),at,now,range_native,close_final=True)
                if action['state']=='finish_current_trajectory':
                    self.assertEqual(old_goal,c.trajectory.goal)
                if action.get('close_response'):
                    corrections.append(action['close_response'])
                if c.state=='holding' and abs(dy)<=4 and at-history[-1][0]>=.03:
                    return c,now,corrections
            delta=c.step(now)
            if delta:
                self.assertEqual(delta[0],0)
                c.committed(delta,now)
                history.append((now,history[-1][1]+delta[1]))
        self.fail('close final failed to settle under delayed observation')

    def test_saturated_response_needs_feedback_and_preserves_input_limits(self):
        for gain in (2.03,2.09,2.316):
            with self.subTest(gain=gain):
                c,t,corrections=self.follow(gain=gain)
                self.assertLess(t,2.)
                self.assertTrue(corrections)
                self.assertAlmostEqual(corrections[-1],gain,delta=.35)
                self.assertEqual(c.tolerance,4.)
                self.assertEqual((c.trajectory.max_speed,c.trajectory.max_acceleration),(1100.,6500.))
                self.assertAlmostEqual(c.vertical_ratio(),.72647)

    def test_brief_crossing_of_deadband_must_still_settle(self):
        _,t,corrections=self.follow(gain=2.316,range_native=20.,drift=-35.,delay=.008,age=.003,period=4)
        self.assertTrue(corrections)
        self.assertLess(t,2.)

    def test_normal_response_and_distant_view_do_not_get_an_override(self):
        for d,g,r in ((40.,.99,.72647),(85.,1.34,1.),(135.,.9,1.),(445.,.52,1.)):
            c,_,corrections=self.follow(gain=g,range_native=d,ratio=r)
            self.assertFalse(corrections)
            self.assertIsNone(c.near_vertical.gain)
            if d>=135.:
                self.assertFalse(c.near_vertical.samples)

    def test_calibration_never_survives_a_new_target_anchor_or_camera_owner(self):
        for key,final,d,gap in ((('other','final','hull'),True,42.,.04),
                (('ship','final','bow'),True,42.,.04),(('ship','final','hull'),False,42.,.04),
                (('ship','final','hull'),True,42.,.26),(('ship','final','hull'),True,78.,.04)):
            c,t,_=self.follow()
            self.assertIsNotNone(c.near_vertical.gain)
            c.observe(key,2001,(0.,1.),t+gap,t+gap,d,close_final=final)
            self.assertIsNone(c.near_vertical.gain)
            self.assertFalse(c.near_vertical.commands)
        c,_,_=self.follow()
        c.halt()
        self.assertFalse(c.near_vertical.samples)
        self.assertFalse(c.near_vertical.commands)
        self.assertIsNone(c.near_vertical.gain)

    def test_drift_or_one_direction_alone_cannot_change_response(self):
        for steps in ([0]*16,[5]*16,[1,-1]*8):
            fit=CadencedAim().near_vertical
            sent=0
            fit.observe(80.,0.,30.)
            for i,dy in enumerate(steps,1):
                fit.committed(dy,i*.04-.01)
                sent+=dy
                fit.observe(80.+44.*i*.04-2.2*sent,i*.04,30.)
                self.assertIsNone(fit.resolve(1.))

    def test_identifies_both_directions_with_lag_and_retires_a_superseded_fit(self):
        fit=CadencedAim().near_vertical
        fit.observe(0.,0.,31.)
        motion=0
        for i in range(1,49):
            t=i*.04
            dy=8 if i%6<3 else -8
            fit.committed(dy,t-.008)
            fit.observe(70*t-motion,t,31.)
            motion+=dy*(2.2 if i<=16 else 1.)
            value=fit.resolve(1.)
            if i==16:self.assertAlmostEqual(value,2.2)
        self.assertIsNone(value)
