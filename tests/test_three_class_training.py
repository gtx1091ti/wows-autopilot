import unittest
from types import SimpleNamespace as NS
from wows_autopilot.three_class_training import ThreeClassTrainingCycle


class ThreeClassTrainingTests(unittest.TestCase):
    def world(self):
        c=ThreeClassTrainingCycle
        return NS(source_session='s',battle_serial=1,ships=[NS(own=True,alive=True,team_id=0,entity_id=1,parameter_id=1,distance_km=0),
            *[NS(own=False,alive=True,team_id=1,entity_id=n+7,parameter_id=p,distance_km=12.) for n,p in enumerate(c.PARAMETER_IDS)]])

    def test_each_requested_type_gets_a_separate_trial(self):
        c=ThreeClassTrainingCycle();w=self.world()
        for n,target in enumerate((7,8,9)):
            self.assertEqual(c(w,None),target)
            c.observe_outcome({'target_id':target,'number':n+1})
        self.assertEqual(c.report()['completed_shots'],3)

    def test_unspotted_or_distant_target_is_not_substituted(self):
        c=ThreeClassTrainingCycle();w=self.world();w.ships[1].distance_km=16.1
        self.assertIsNone(c(w,8))
        w.ships[1].distance_km=16.;self.assertEqual(c(w,8),7)
        c.observe_outcome({'target_id':7,'number':1})
        w.ships=[s for s in w.ships if s.entity_id!=8]
        self.assertIsNone(c(w,7))

    def test_wrong_target_outcome_cannot_advance_cycle(self):
        c=ThreeClassTrainingCycle();w=self.world();c(w,None)
        with self.assertRaises(ValueError):c.observe_outcome({'target_id':8,'number':1})

    def test_optional_two_target_cycle_never_waits_for_hidden_destroyer(self):
        c=ThreeClassTrainingCycle(skip_destroyer=True);w=self.world()
        w.ships=[s for s in w.ships if s.entity_id!=9]
        for n,target in enumerate((7,8,7,8)):
            self.assertEqual(c(w,None),target)
            c.observe_outcome({'target_id':target,'number':n+1})
        self.assertEqual(c.report()['parameter_ids'],(4276041424,4273911792))
