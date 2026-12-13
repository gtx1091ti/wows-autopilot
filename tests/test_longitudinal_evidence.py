import unittest
from math import sin,cos
from wows_autopilot.longitudinal_evidence import assess_longitudinal_change


class LongitudinalEvidenceTests(unittest.TestCase):
    def rows(self,acceleration=0.,omega=0.,pulse=False):
        rows=[];scale=.0026854
        for n in range(17):
            t=n*.5;distance=scale*(20*t+.5*acceleration*t*t)
            if pulse:distance+=(-.004,-.008,0.)[n%3]
            if omega:
                radius=20*scale/omega;position=(radius*(1-cos(omega*t)),radius*sin(omega*t))
            else:position=(0.,distance)
            rows.append(dict(sequence=n,game_clock=t,heading_radians=omega*t,position_km=position))
        return rows

    def test_turning_at_constant_speed_does_not_become_longitudinal_acceleration(self):
        result=assess_longitudinal_change(self.rows(omega=.12))
        self.assertFalse(result['acceleration_supported'])
        self.assertAlmostEqual(result['longitudinal_acceleration_knots_s'],0.,places=7)

    def test_periodic_position_update_pulses_do_not_trigger_acceleration(self):
        self.assertFalse(assess_longitudinal_change(self.rows(pulse=True))['acceleration_supported'])

    def test_acceleration_and_braking_are_supported_without_future_extrapolation(self):
        for acceleration,state in ((.8,'speeding_up'),(-.8,'slowing_down')):
            result=assess_longitudinal_change(self.rows(acceleration=acceleration,pulse=True))
            self.assertTrue(result['acceleration_supported'])
            self.assertEqual(result['state'],state)
            self.assertAlmostEqual(result['longitudinal_acceleration_knots_s'],acceleration,delta=.1)
            self.assertFalse(result['is_statistical_confidence'])
            self.assertFalse(result['weapon_release_authorized'])

    def test_gap_and_short_history_cannot_claim_a_speed_change(self):
        self.assertEqual(assess_longitudinal_change(self.rows()[:6])['state'],'insufficient_history')
        rows=self.rows();rows[7]['game_clock']+=2
        with self.assertRaises(ValueError):assess_longitudinal_change(rows)


if __name__=='__main__':unittest.main()
