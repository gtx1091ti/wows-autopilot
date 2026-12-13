import json
import unittest
from pathlib import Path
from wows_autopilot.motion_runtime import resource_motion
from wows_autopilot.control_rollout import Controls,MotionState
from wows_autopilot.ship_motion_inputs import hull_envelope

ASSETS=Path(__file__).resolve().parents[1]/'assets/parameters/13699633'


class ResourceMotionTests(unittest.TestCase):
    def test_variant_changes_motion_without_a_schlieffen_fit(self):
        r=json.loads((ASSETS/'PVSB010_Libertad.json').read_bytes())
        normal,bundle=resource_motion(r,'A_Hull','A_Engine')
        altered,_=resource_motion(r,'A_Hull','A_Engine',modifiers={'SGRudderTime':.8})
        self.assertEqual(bundle['hullDimensionsM'],dict(length=294.9,beam=36.3))
        self.assertAlmostEqual(bundle['kinematics']['turning_radius_km'],.91)
        self.assertIsNone(normal.alternative_platform(Controls(3,2),24.))
        start=MotionState(0.,0.,0.,20.,0.,0.,1.)
        self.assertGreater(altered.advance(start,Controls(4,2),.5).rudder_fraction,
                           normal.advance(start,Controls(4,2),.5).rudder_fraction)
        self.assertFalse(bundle['identity']['live_verified'])

    def test_unresolved_variant_and_bad_geometry_are_not_guessed(self):
        r=json.loads((ASSETS/'PJSD012_Shimakaze_1943.json').read_bytes())
        with self.assertRaisesRegex(ValueError,'unbound hull'):
            resource_motion(r,'A_Hull','EngineDefault')
        with self.assertRaises(ValueError):hull_envelope({'size':[0,33]},.03)
        self.assertAlmostEqual(hull_envelope({'size':[129.8,11.2]},.03)['halfLengthKm'],.1298)

