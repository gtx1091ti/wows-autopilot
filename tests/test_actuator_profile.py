import unittest
from wows_autopilot.actuator_profile import rudder_actuator,motion_parameters


class ActuatorProfileTests(unittest.TestCase):
    def test_schlieffen_source_matches_measured_slew(self):
        a=rudder_actuator({'rudderTime':21.04,'maxRudderAngle':30})
        self.assertAlmostEqual(a['full_traverse_seconds'],16.122605363984675)
        self.assertLess(abs(a['rudder_rate_per_second']/.12400954537077774-1),.001)

    def test_modifier_scales_time_and_inverse_rate(self):
        a=rudder_actuator({'rudderTime':10,'maxRudderAngle':35})
        b=rudder_actuator({'rudderTime':10,'maxRudderAngle':35},{'SGRudderTime':.8})
        self.assertAlmostEqual(b['full_traverse_seconds'],a['full_traverse_seconds']*.8)
        self.assertAlmostEqual(b['rudder_rate_per_second'],a['rudder_rate_per_second']/.8)

    def test_compiled_actuator_is_identity_bound(self):
        a={**rudder_actuator({'rudderTime':10,'maxRudderAngle':35}),'parameter_id':123,'build':'test'}
        p=motion_parameters({'parameters':{},'ship_parameter_id':123,'build':'test'},{'actuator':a})
        self.assertEqual(p.max_rudder_angle_deg,35)
        with self.assertRaises(ValueError):motion_parameters({'parameters':{},'ship_parameter_id':456,'build':'test'},{'actuator':a})
