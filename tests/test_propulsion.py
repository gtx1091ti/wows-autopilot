import unittest
from dataclasses import replace
from wows_autopilot.propulsion import PropulsionParameters,PropulsionState,advance

class PropulsionTests(unittest.TestCase):
    def setUp(self):
        self.p=PropulsionParameters(34.1,13.425,1.78,.445,23,11.5,2.5,2.5,2.5,2.5)

    def test_stop_from_either_direction_reaches_rest_without_reversing(self):
        for initial in (-10,20):
            state=PropulsionState(initial,0,-1 if initial<0 else 4)
            for _ in range(50):
                state,_=advance(state,0,self.p,3)
                self.assertGreaterEqual(state.speed*initial,0)
            self.assertEqual(state.speed,0)

    def test_engine_power_history_changes_future_acceleration(self):
        cold,_=advance(PropulsionState(10,0,4),4,self.p,1)
        warm,_=advance(PropulsionState(10,1.78,4),4,self.p,1)
        self.assertGreater(warm.speed,cold.speed)

    def test_turn_drag_decelerates_even_from_exact_full_speed(self):
        state=PropulsionState(self.p.max_forward,self.p.power_forward,4)
        for _ in range(20):state,_=advance(state,4,self.p,3,1/.75**2)
        self.assertAlmostEqual(state.speed,self.p.max_forward*.75,delta=.1)

    def test_low_gear_settles_without_unbounded_boost(self):
        state=PropulsionState()
        for _ in range(40):state,_=advance(state,1,self.p,3)
        self.assertAlmostEqual(state.speed,self.p.max_forward/4)

    def test_boost_overrides_low_speed_parameters_and_adds_speed_bonus(self):
        hull={'maxSpeed':30.,'enginePower':100000.,'tonnage':40000.,'backwardPowerCoef':4.}
        engine={'speedCoef':0.,'forwardEngineUpTime':60.,'backwardEngineUpTime':30.,
            'forwardEngineForsag':2.5,'backwardEngineForsag':2.5,
            'forwardEngineForsagMaxSpeed':2.5,'backwardEngineForsagMaxSpeed':2.5}
        modifiers={'speedCoef':1.05,'engineForwardForsageMaxSpeed':2.4,'engineForwardUpTime':.5}
        normal=PropulsionParameters.from_components(hull,engine,modifiers)
        boosted=PropulsionParameters.from_components(hull,engine,modifiers,active_boost_logic={
            'boostCoeff':.08,'forwardEngineForsagMaxSpeed':10.,'forwardEngineForsag':1.75})
        self.assertEqual(normal.boost_limit_forward,6)
        self.assertEqual(boosted.boost_limit_forward,10)
        self.assertEqual(boosted.boost_forward,1.75)
        self.assertAlmostEqual(boosted.max_forward,30*1.13)
        self.assertEqual(boosted.spool_forward,normal.spool_forward)

    def test_long_acceleration_cannot_exceed_ship_or_gear_speed_limit(self):
        for gear in (1,2,3,4,-1):
            state=PropulsionState()
            limit=self.p.max_forward*gear/4 if gear>=0 else -self.p.max_reverse
            for _ in range(100):
                state,_=advance(state,gear,self.p,3)
                self.assertLessEqual(abs(state.speed),abs(limit)+1e-9)
        with self.assertRaises(ValueError):replace(self.p,spool_forward=0)
