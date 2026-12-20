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
