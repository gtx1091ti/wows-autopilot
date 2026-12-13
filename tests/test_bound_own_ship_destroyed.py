import unittest
from wows_autopilot.asymmetric_battle_plan import bound_own_ship_destroyed


class BoundOwnShipDestroyedTests(unittest.TestCase):
    def test_matching_death_and_health_signals_required(self):
        plan={'battle_identity':{'own_entity_id':25461}}
        health={'isAlive':False,'value':0.,'max':76100.}
        frame={'own_ship':{'uiId':25461,'alive':0},
               'components':{'visible_entities':{'25461':{'health':health}}}}
        self.assertTrue(bound_own_ship_destroyed(frame,plan))
        for patch in ({'isAlive':True},{'value':1},{'value':None},{'max':0}):
            with self.subTest(patch=patch):
                modified=dict(frame,components={'visible_entities':{'25461':{'health':dict(health,**patch)}}})
                self.assertFalse(bound_own_ship_destroyed(modified,plan))
        self.assertFalse(bound_own_ship_destroyed(dict(frame,own_ship={'uiId':2,'alive':0}),plan))
        self.assertFalse(bound_own_ship_destroyed(dict(frame,own_ship={}),plan))
