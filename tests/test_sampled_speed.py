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

    def test_spool_uses_ship_time_constant_not_a_fixed_speed_bonus(self):
        from wows_autopilot.sampled_speed import spool_adjustment
        from wows_autopilot.control_rollout import MotionState
        from dataclasses import replace
        s=MotionState(0,0,0,6,0,0,1.,3)
        for spool in (5.,11.,20.):
            p=NS(propulsion=NS(max_forward=30.,power_forward=2.,spool_forward=spool))
            def correction(state=s,dt=.5,gear=3,noise=.01):
                return spool_adjustment(state,Controls(gear,0),(6.,noise),p,dt)
            self.assertAlmostEqual(correction(),1/spool)
            self.assertAlmostEqual(correction(replace(s,engine_power=1.99)),.01)
            self.assertEqual(correction(dt=1.2),0)
            self.assertEqual(correction(gear=4),0)
            self.assertEqual(correction(noise=1.),0)
            for change in [dict(engine_cruising=True),dict(engine_downshift=True),
                           dict(obstructed=True),dict(engine_power=-.2),dict(speed_knots=25.)]:
                self.assertEqual(correction(replace(s,**change)),0)

    def test_observer_does_not_accumulate_forecast_power(self):
        from wows_autopilot.motion_observer import MotionObserver
        from wows_autopilot.motion_runtime import load_shared_motion
        from pathlib import Path
        model,_=load_shared_motion(Path(__file__).resolve().parents[1],
                                    candidate_path='output/controlled-motion-candidate-v9.json')
        observers=[MotionObserver(model.parameters,42,42,dynamics=model,allow_moving_start=True) for _ in range(2)]
        scale=model.parameters.km_per_second_per_knot
        deltas=[]
        for n in range(9):
            t=1.+n*.5
            z=t*6.*scale
            own=NS(own=True,map_xy=(.5,.5-z/42),metric_xz_km=(0,z),native_xz=(0,z/.03),heading_degrees=0.)
            w=NS(source_session='s',battle_serial=1,map_name='test',sequence=n,game_clock=t,
                 speed_knots=6.,telegraph=3,rudder_command=0,rudder_radians=0.,ships=(own,),native_unit_km=.03)
            plain=observers[0].sample(w)
            w.native_position_samples=tuple((t-i/60,0.,(t-i/60)*6*scale/.03) for i in range(23,-1,-1))
            fast=observers[1].sample(w)
            self.assertEqual(observers[0].previous,observers[1].previous)
            self.assertAlmostEqual(plain.state.engine_power+fast.sampled_power_delta,fast.state.engine_power)
            deltas.append(fast.sampled_power_delta)
        self.assertTrue(any(d>0 for d in deltas))
