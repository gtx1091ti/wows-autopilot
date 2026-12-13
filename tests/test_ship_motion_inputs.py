import json
import unittest
from pathlib import Path
from wows_autopilot.ship_components import unique_component
from wows_autopilot.ship_motion_inputs import ShipMotionInputs

ROOT=Path(__file__).resolve().parents[1]/'assets/parameters/13699633'


class ShipMotionInputTests(unittest.TestCase):
    def test_same_calculation_resolves_each_hull_and_engine(self):
        for path in ROOT.glob('P*.json'):
            with self.subTest(ship=path.stem):
                raw=json.loads(path.read_bytes())['raw_ship']
                hull,engine=unique_component(raw,'hull'),unique_component(raw,'engine')
                stock=ShipMotionInputs.from_components(hull,engine)
                modified=ShipMotionInputs.from_components(hull,engine,{'speedCoef':1.05,'SGRudderTime':.8})
                self.assertEqual(stock.turning_radius_km,hull['turningRadius']/1000)
                self.assertEqual(stock.hull_resource_values['mass'],hull['mass'])
                self.assertAlmostEqual(modified.actuator['center_to_full_seconds'],stock.actuator['center_to_full_seconds']*.8)
                self.assertAlmostEqual(modified.propulsion.max_forward,stock.propulsion.max_forward*1.05)
