import unittest
from dataclasses import replace
from types import SimpleNamespace as N

from wows_autopilot.control_rollout import Controls, MotionState
from wows_autopilot.motion_observer import forecast_power


class PowerTests(unittest.TestCase):
    def setUp(self):
        self.ship = N(power_forward=2., boost_limit_forward=6.)
        self.model = N(parameters=N(propulsion=self.ship), advance=lambda state, c, dt: state)
        self.world = N(sequence=9, game_clock=4., speed_knots=21.)
        self.order = Controls(4, 0)
        self.state = MotionState(0, 0, 0, 21., 0, 0, 1., 4, n_points=5)
        self.anchor = (8, 3.5, replace(self.state, speed_knots=20.), self.order, 20.)

    def predict(self, state=None):
        return forecast_power(self.model, self.anchor, self.world, state or self.state, self.order)

    def test_correction_is_ship_scaled_and_does_not_mutate_measurements(self):
        self.assertEqual(self.predict(), replace(self.state, engine_power=1.25))
        self.ship.power_forward = 4.
        self.assertEqual(self.predict(), replace(self.state, engine_power=1.5))
        self.assertEqual(self.state.engine_power, 1.)
        self.assertEqual(self.anchor[2].engine_power, 1.)

    def test_smaller_residual_bounds_braking(self):
        self.world.speed_knots = 19.95
        out = self.predict(replace(self.state, speed_knots=19.8))
        self.assertAlmostEqual(out.engine_power, .95)

    def test_conflict_boost_cruise_gaps_and_command_changes_do_not_correct(self):
        for kwargs in (dict(engine_cruising=True), dict(obstructed=True), dict(n_points=4),
                       dict(speed_knots=19.8), dict(engine_power=-.4)):
            state = replace(self.state, **kwargs)
            self.assertIs(self.predict(state), state)
        self.ship.boost_limit_forward = 20.
        self.assertIs(self.predict(), self.state)
        self.ship.boost_limit_forward = 6.
        self.world.sequence += 1
        self.assertIs(self.predict(), self.state)
        self.world.sequence -= 1
        self.order = Controls(3, 0)
        self.assertIs(self.predict(), self.state)
