import unittest
from tools.summarize_direct_motion import summarize

class DirectMotionSummaryTests(unittest.TestCase):
    def test_real_zero_is_a_candidate_but_none_and_failures_are_not(self):
        f={'own_ship':{'uiId':1,'teamId':0},'visible_ships':[{'uiId':2,'teamId':1,
            'direct_motion_probe':{'state':'sampled','values':{'speed':{'state':'value_unvalidated','value':0.},
                'getAcceleration':{'state':'returned_none','value':None},'getYawRate':{'state':'read_failed'}}}}]}
        result=summarize([f]);candidates=result['enemy_direct_value_candidates']
        self.assertEqual(candidates['speed_or_velocity'][0]['examples'],[0.])
        self.assertEqual(candidates['acceleration'],[]);self.assertEqual(candidates['turn_rate'],[])
        self.assertFalse(result['units_or_physical_accuracy_verified'])

    def test_no_samples_does_not_mean_interfaces_were_checked_and_missing(self):
        self.assertEqual(summarize([])['state'],'no_interface_samples_yet')
