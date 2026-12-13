from dataclasses import asdict
from pathlib import Path
import unittest
from wows_autopilot.combat_loop import sent_rudder_forecast,sent_helm_forecast
from wows_autopilot.control_rollout import MotionState
from wows_autopilot.motion_runtime import load_shared_motion


class SentRudderForecastTests(unittest.TestCase):
    def test_preserves_physical_rudder_and_applies_only_one_step(self):
        model,_=load_shared_motion(Path(__file__).resolve().parents[1])
        state=MotionState(0,0,0,26,0,0,1.,4)
        validation=dict(validation_game_clock=10.,source_sequence=20,observed_controls=dict(telegraph=4,rudder=0),
                        actuation_motion_estimate=asdict(state))
        path=sent_rudder_forecast(model,validation,1,10.1)
        self.assertEqual(path['points'][0]['rudder_fraction'],0.)
        self.assertGreater(path['points'][0]['north'],0.)
        self.assertGreater(path['points'][1]['rudder_fraction'],0.)
        self.assertLessEqual(path['points'][-1]['rudder_fraction'],.5)
        self.assertEqual(path['points'][-1]['seconds'],5)
        self.assertIsNone(sent_rudder_forecast(model,validation,2,10.1))
        self.assertIsNone(sent_rudder_forecast(model,validation,1,9.9))
        both=sent_helm_forecast(model,validation,[('rudder',1,10.2),('telegraph',3,10.05)],10.2)
        self.assertEqual(both['controls'],{'rudder':1,'telegraph':3})
        self.assertEqual(both['points'][0]['rudder_fraction'],0.)
        gear_only=sent_helm_forecast(model,validation,[('telegraph',3,10.1)],10.1)
        self.assertEqual(gear_only['controls'],{'telegraph':3,'rudder':0})
        self.assertEqual(gear_only['points'][-1]['rudder_fraction'],0.)
        self.assertAlmostEqual(gear_only['points'][0]['speed_knots'],path['points'][0]['speed_knots'])
        self.assertIsNone(sent_helm_forecast(model,validation,[('rudder',1,10.1),('rudder',2,10.2)],10.2))
