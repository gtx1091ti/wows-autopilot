import unittest
from tools.verify_marker_step import intervals,summary
from wows_autopilot.control_rollout import Controls


class MarkerReplayTest(unittest.TestCase):
    def test_distinct_timestamps(self):
        start=Controls(1,0)
        end=Controls(2,-1)
        pieces=intervals(1,1.5,start,end,[(1.25,'q'),(1.125,'w')])
        self.assertEqual(pieces,[(.125,start),(.125,Controls(2,0)),(.25,end)])

    def test_ambiguous_inputs_are_excluded(self):
        start=Controls(1,0)
        for inputs in ([],[(1.2,'w'),(1.3,'s')],[(1.5,'w')],[(float('nan'),'w')]):
            self.assertIsNone(intervals(1,1.5,start,Controls(2,0),inputs))
        self.assertIsNone(intervals(1,2,start,start,[]))

    def test_pair_of_keys_on_one_frame_does_not_count_as_two_orders(self):
        r=dict(h=1,changes=1,pulses=2,baseline=1,candidate=2)
        self.assertNotIn('1s-multiple',summary([r]))
        self.assertEqual(summary([r,dict(r,changes=2)])['1s-multiple']['n'],1)
