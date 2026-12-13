import math
import unittest
from types import SimpleNamespace as NS
from wows_autopilot.sampled_speed import trace_rows,estimate,blend_speed
from wows_autopilot.control_rollout import Controls


class SampledSpeedTests(unittest.TestCase):
    def packet(self):
        return {'clock':'game_seconds','errors':0,
                'rows':[[i/60,0.,(.0026854/.03)*(6*i/60+(i/60)**2)] for i in range(31)]}

    def test_native_velocity_uses_physical_clock_and_signed_heading(self):
        samples=trace_rows(self.packet())
        for heading,expected in [(0,7),(180,-7),(90,0)]:
            v,noise=estimate(samples,.5,.03,heading,.0026854)
            self.assertAlmostEqual(v,expected)
            self.assertLess(noise,1e-8)

    def test_gaps_bad_metadata_and_future_samples_are_rejected(self):
        rows=trace_rows(self.packet())
        for data in [rows[:12],rows[::6],rows[::-1],rows[:18]+rows[24:],rows[:17]+rows[16:]]:
            self.assertIsNone(estimate(data,.5,.03,0,.0026854))
        self.assertIsNone(estimate(rows,.49,.03,0,.0026854))
        for bad in ({'errors':1},{'rows':[[1.,1.,math.nan]]*12},{'clock':'ticks'},{'rows':[True]*10}):
            self.assertFalse(trace_rows(dict(self.packet(),**bad)))

    def test_blending_is_relative_to_ship_speed(self):
        for cap in (18.,25.,34.,43.):
            params=NS(propulsion=NS(max_forward=cap))
            for fraction,expected in ((.2,1.),(.375,.5),(.6,0.)):
                state=NS(speed_knots=cap*fraction,obstructed=False)
                value=blend_speed(state,Controls(4,1),(state.speed_knots-1,.04),params)
                self.assertAlmostEqual(value,state.speed_knots-expected)
            state=NS(speed_knots=cap*.2,obstructed=False)
            for gear,fast,noise in [(0,state.speed_knots-1,.01),(-1,state.speed_knots-1,.01),
                                    (4,cap,.01),(4,state.speed_knots-1,2.),(4,-1,.02)]:
                self.assertEqual(blend_speed(state,Controls(gear,0),(fast,noise),params),state.speed_knots)
            state.obstructed=True
            self.assertEqual(blend_speed(state,Controls(4,0),(state.speed_knots-1,0.),params),state.speed_knots)
