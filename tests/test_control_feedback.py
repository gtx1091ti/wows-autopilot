import unittest
from wows_autopilot.control_feedback import ControlFeedback
from wows_autopilot.control_rollout import Controls

class FeedbackTests(unittest.TestCase):
    def test_unexpected_helm_state_discards_only_that_axis_until_stable(self):
        from wows_autopilot.control_feedback import ParallelHelmFeedback
        f=ParallelHelmFeedback()
        start=Controls(2,-1)
        goal=Controls(4,2)
        for key in ('e','w'):
            f.submitted(key,start,goal,1233,0.)
        self.assertEqual(f.keys(start,goal,1234,.4),[])
        self.assertEqual(f.keys(Controls(2,-2),goal,1235,.9),[])
        self.assertEqual([p[0] for p in f.pending_commands()],['telegraph'])
        self.assertEqual(f.last_conflict['rudder']['expected'],0)
        self.assertEqual(f.keys(Controls(3,-2),goal,1235,.95),['w'])
        self.assertEqual(f.keys(Controls(3,1),goal,1236,1.4),['w'])
        self.assertCountEqual(f.keys(Controls(3,1),goal,1237,1.9),['w','e'])

    def test_interval_wakeup_expires_on_new_frame_or_revised_goal(self):
        from wows_autopilot.control_feedback import ParallelHelmFeedback
        for change in ('new_frame','cancel','other_axis'):
            f=ParallelHelmFeedback()
            goal=Controls(4,0)
            f.submitted('w',Controls(0,0),goal,52,1.)
            self.assertEqual(f.keys(Controls(1,0),goal,53,1.193),[])
            if change=='new_frame':
                self.assertFalse(f.take_interval_wakeup(54,1.26))
            elif change=='cancel':
                self.assertEqual(f.keys(Controls(1,0),Controls(1,0),53,1.21),[])
            else:
                self.assertEqual(f.keys(Controls(1,0),Controls(4,1),53,1.21),['e'])
            self.assertFalse(f.take_interval_wakeup(53,1.26))

    def test_pending_without_ack_does_not_schedule_interval_wakeup(self):
        from wows_autopilot.control_feedback import ParallelHelmFeedback
        f=ParallelHelmFeedback()
        f.submitted('q',Controls(4,0),Controls(4,-2),10,1.)
        self.assertEqual(f.keys(Controls(4,0),Controls(4,-2),11,1.19),[])
        self.assertFalse(f.take_interval_wakeup(11,1.26))

    def test_parallel_opening_requires_three_unique_neutral_confirmations_and_replans(self):
        from wows_autopilot.control_feedback import ParallelHelmFeedback
        f=ParallelHelmFeedback()
        start=Controls(0,0);goal=Controls(4,-2)
        for k in ('w','q'):f.submitted(k,start,goal,1,0.)
        for i in (2,2,3,3):
            f.acknowledge(Controls(0,-1),i,1.6)
        self.assertEqual(f.departure_misses,0)
        self.assertNotIn('w',f.keys(Controls(0,-1),goal,4,1.7))
        self.assertEqual(f.departure_misses,1)
        self.assertNotIn('w',f.keys(Controls(0,-1),Controls(0,-2),5,2.2))
        self.assertIn('w',f.keys(Controls(0,-1),goal,5,2.2))
        f.acknowledge(Controls(1,-1),6,2.7)
        self.assertFalse(f.departure_open)

    def test_missing_receipt_waits_for_new_frame_and_current_strategy(self):
        f=ControlFeedback(replan_missed_input=True);current=Controls(2,0)
        f.submitted('w',current,Controls(4,0),30,1.)
        self.assertIsNone(f.preview_key(current,Controls(4,0),37,4.5))
        self.assertEqual(f.preview_key(current,Controls(2,1),38,5.),'e')

    def test_damage_abandons_only_the_matching_axis_on_a_newer_frame(self):
        current=Controls(3,0)
        f=ControlFeedback()
        f.submitted('q',current,Controls(3,-1),1077,10.)
        self.assertFalse(f.acknowledge(current,1077,11.,{'rudder'}))
        self.assertFalse(f.acknowledge(current,1078,12.,{'telegraph'}))
        self.assertTrue(f.acknowledge(current,1083,14.,{'rudder'}))
        self.assertEqual(f.next_key(current,Controls(4,0),1083,14.),'w')

    def test_observed_acknowledgment_precedes_next_axis(self):
        f=ControlFeedback();target=Controls(1,-1)
        self.assertEqual(f.next_key(Controls(0,0),target,1,0),'w')
        self.assertIsNone(f.next_key(Controls(0,0),target,2,1))
        self.assertEqual(f.next_key(Controls(1,0),target,3,1.5),'q')
        self.assertIsNone(f.next_key(target,target,4,2))

    def test_no_blind_retry_after_failed_input(self):
        f=ControlFeedback();f.next_key(Controls(0,0),Controls(1,0),1,0)
        with self.assertRaises(RuntimeError):f.next_key(Controls(0,0),Controls(1,0),2,4)

    def test_opening_full_throttle_rechecks_latest_goal_after_three_distinct_unchanged_frames(self):
        for latest in (Controls(4,0),Controls(0,0)):
            f=ControlFeedback(recover_initial_throttle=True);stopped=Controls(0,0)
            self.assertEqual(f.next_key(stopped,Controls(4,2),2,0),'w')
            for seq in (3,4,5):self.assertIsNone(f.preview_key(stopped,latest,seq,seq/4))
            self.assertEqual(f.next_key(stopped,latest,9,3.1),'w' if latest.telegraph else None)
            if latest.telegraph:
                with self.assertRaises(RuntimeError):f.next_key(stopped,latest,16,6.2)

    def test_two_confirmed_departure_misses_keep_other_work_running_and_accept_late_feedback(self):
        f=ControlFeedback(recover_initial_throttle=True)
        stopped=Controls(0,0); full=Controls(4,2)
        self.assertEqual(f.next_key(stopped,full,2,.54),'w')
        for seq in range(3,9):
            self.assertIsNone(f.next_key(stopped,full,seq,.54+.45*(seq-2)))
        self.assertEqual(f.next_key(stopped,full,9,3.71),'w')
        for seq in range(10,17):
            self.assertIsNone(f.next_key(stopped,full,seq,3.71+.5*(seq-9)))
        self.assertIsNone(f.pending)
        self.assertEqual(f.last_departure_miss['sent_frame'],9)
        self.assertEqual(f.last_departure_miss['unchanged_frames'],6)
        self.assertEqual(f.last_departure_miss['misses'],2)
        self.assertIsNone(f.next_key(stopped,full,17,8.))
        self.assertIsNone(f.next_key(stopped,stopped,18,10.))
        self.assertEqual(f.next_key(stopped,full,19,10.1),'w')
        self.assertEqual(f.next_key(Controls(1,0),full,20,10.6),'w')
        self.assertFalse(f.departure_open)


class WireOrderTests(unittest.TestCase):
    """Live battle 4 (2026-12-09): a flickering telegraph must not starve the rudder."""
    def test_rudder_precedes_telegraph_with_way_on(self):
        from wows_autopilot.control_feedback import next_axis
        self.assertEqual(next_axis(Controls(3,0),Controls(4,2)),'rudder')
        self.assertEqual(next_axis(Controls(4,0),Controls(3,-2)),'rudder')

    def test_braking_reversing_and_getting_under_way_keep_telegraph_first(self):
        from wows_autopilot.control_feedback import next_axis
        self.assertEqual(next_axis(Controls(4,0),Controls(0,2)),'telegraph')
        self.assertEqual(next_axis(Controls(2,0),Controls(-1,2)),'telegraph')
        self.assertEqual(next_axis(Controls(0,0),Controls(4,2)),'telegraph')
        self.assertEqual(next_axis(Controls(1,0),Controls(4,2)),'telegraph')

    def test_jammed_axis_is_skipped(self):
        from wows_autopilot.control_feedback import next_axis
        self.assertEqual(next_axis(Controls(3,0),Controls(4,2),('rudder',)),'telegraph')
        self.assertEqual(next_axis(Controls(3,0),Controls(4,0),('telegraph',)),None)

    def test_flickering_telegraph_request_still_steps_the_rudder(self):
        f=ControlFeedback()
        keys=[]
        current=Controls(3,0)
        for i,gear in enumerate([4,3,4,0,4,3]):
            key=f.next_key(current,Controls(gear,2),i*2,i*1.)
            keys.append(key)
            if key=='e':current=Controls(current.telegraph,current.rudder+1)
            elif key=='q':current=Controls(current.telegraph,current.rudder-1)
            elif key=='w':current=Controls(current.telegraph+1,current.rudder)
            elif key=='s':current=Controls(current.telegraph-1,current.rudder)
            f.acknowledge(current,i*2+1,i*1.+.5)
        self.assertGreaterEqual(keys.count('e'),2)
