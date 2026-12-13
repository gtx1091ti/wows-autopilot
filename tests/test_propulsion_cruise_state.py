import unittest
from wows_autopilot.propulsion import PropulsionParameters,PropulsionState,advance


class CruiseStateTests(unittest.TestCase):
    def setUp(self):self.p=PropulsionParameters(34.1,13.425,1.78,.445,11.5,5.75,2.5,2.5,6,6)

    def test_small_forward_speed_offset_does_not_apply_reverse_thrust(self):
        s=PropulsionState(17.2,.445,2,False,True)
        after,_=advance(s,2,self.p,1,cruise_turn_compensation=1)
        self.assertGreater(after.power,0);self.assertGreater(after.speed,17.15)

    def test_small_reverse_speed_offset_does_not_apply_forward_thrust(self):
        s=PropulsionState(-13.55,-.445,-1,False,True)
        after,_=advance(s,-1,self.p,1,cruise_turn_compensation=1)
        self.assertLess(after.power,0);self.assertLess(after.speed,-13.5)

    def test_explicit_stop_leaves_cruise_mode_and_brakes(self):
        after,_=advance(PropulsionState(17.2,.445,2,False,True),0,self.p,1,cruise_turn_compensation=1)
        self.assertFalse(after.cruising);self.assertLess(after.power,0);self.assertLess(after.speed,17.1)

    def test_low_gear_steady_state_does_not_retrigger_starting_boost(self):
        p=PropulsionParameters(16,8,1.78,.445,11.5,5.75,2.5,2.5,6,6)
        after,_=advance(PropulsionState(4,1.78/16,1,False,True),1,p,1,cruise_turn_compensation=1)
        self.assertAlmostEqual(after.speed,4.)

    def test_braking_turn_coupling_does_not_change_powered_turn_or_straight_brake(self):
        s=PropulsionState(20,1.,4,False,True)
        a,_=advance(s,4,self.p,1,1.7,cruise_turn_compensation=1,braking_turn_drag_fraction=.09)
        b,_=advance(s,4,self.p,1,1.7,cruise_turn_compensation=1)
        self.assertEqual(a,b)
        a,_=advance(s,0,self.p,1,1.,braking_turn_drag_fraction=.09)
        b,_=advance(s,0,self.p,1,1.)
        self.assertEqual(a,b)
        low,_=advance(s,0,self.p,1,1.7,braking_turn_drag_fraction=.09)
        full,_=advance(s,0,self.p,1,1.7)
        self.assertGreater(low.speed,full.speed)
