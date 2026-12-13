"""Exhaustive command timing must respect the pending pulse and conservative sweep."""
from dataclasses import replace
import unittest

from tools.search_channel_escape import EscapeSearch
from wows_autopilot.control_rollout import Controls, MotionState

class Model:
    def alternative_platform(self,control,reference):return None
    def advance(self,state,control,dt,platform=None):
        return replace(state,x=state.x+dt*(1 if control.rudder==0 else -1))

class Wall:
    def __init__(self,edge,uncertain=False):
        self.edge=edge;self.uncertain=uncertain
    def gap(self,x,n,h):return self.edge-x
    def swept_lower_bound(self,a,b,first,last):
        return -1 if self.uncertain else min(first,last)

class EscapeTests(unittest.TestCase):
    def setUp(self):self.state=MotionState(0,0,0,1,0,0)
    def test_contact_before_first_ack_rules_out_all_new_commands(self):
        s=EscapeSearch(Model(),Wall(1.5),horizon=4)
        self.assertIsNone(s.search(self.state,Controls(2,0)))
        self.assertEqual((s.visited,s.contact_prunes,s.latest_contact),(1,1,6))
    def test_waiting_for_original_pulse_can_make_contact_inevitable(self):
        model=Model();shore=Wall(2.25)
        self.assertIsNotNone(EscapeSearch(model,shore,4).search(self.state,Controls(2,0)))
        self.assertIsNone(EscapeSearch(model,shore,4).search(self.state,Controls(2,0),('s',2)))
    def test_positive_endpoints_with_negative_sweep_are_unresolved(self):
        s=EscapeSearch(Model(),Wall(100,True),horizon=2)
        self.assertIsNone(s.search(self.state,Controls(2,0)))
        self.assertGreater(s.ambiguous_leaves,0)
