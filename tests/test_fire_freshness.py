import unittest
from wows_autopilot.fire_freshness import ShotFreshness
from wows_autopilot.windows_input import BoundedInput
from tests.test_windows_input import Clock, FakeBackend


class FireFreshnessTests(unittest.TestCase):
    def state(self, **overrides):
        fields = dict(anchor_game_clock=100., anchor_monotonic=0.,
                      weapon_observed_at=99.9, geometry_observed_at=99.98,
                      motion_observed_at=99.98, plan_observed_at=99.5)
        return ShotFreshness(**dict(fields, **overrides))

    def test_fresh_check_does_not_claim_server_freshness(self):
        result = self.state().require_current(.02)
        self.assertAlmostEqual(result['ages_seconds']['weapon'], .12)
        self.assertFalse(result['source_update_times_verified'])

    def test_each_input_has_its_own_deadline(self):
        for name, stamp in [('weapon', 99.84), ('geometry', 99.84),
                            ('motion', 99.74), ('plan', 98.89)]:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                self.state(**{name+'_observed_at': stamp}).require_current(0.)
        with self.assertRaisesRegex(ValueError, 'geometry'):
            self.state(geometry_observed_at=100.1).require_current(0.)

    def test_disk_work_after_initial_check_cannot_fire_expired_state(self):
        clock, backend = Clock(), FakeBackend()
        io = BoundedInput(backend, lambda: clock.now, clock.sleep)
        freshness = self.state()
        freshness.require_current(clock.now)
        clock.sleep(.08)  # A delayed reservation/log write, after the first check.
        with self.assertRaisesRegex(ValueError, 'weapon'):
            io.click(before_press=lambda: freshness.require_current(clock.now))
        self.assertEqual(backend.events, [])
        self.assertTrue(io.cancel.is_set())

    def test_guard_follows_backend_focus_checks(self):
        clock, backend = Clock(), FakeBackend()
        backend.assert_target = lambda: clock.sleep(.03)
        io = BoundedInput(backend, lambda: clock.now, clock.sleep)
        with self.assertRaisesRegex(ValueError, 'weapon'):
            io.click(before_press=lambda: self.state().require_current(clock.now))
        self.assertEqual(backend.events, [])

    def test_late_modifier_wait_releases_modifier_without_firing(self):
        clock, backend = Clock(), FakeBackend()
        io = BoundedInput(backend, lambda: clock.now, clock.sleep)
        with self.assertRaisesRegex(ValueError, 'weapon'):
            io.click((600, 300), ctrl=True,
                     before_press=lambda: self.state().require_current(clock.now))
        self.assertEqual(backend.events, [('key_down', 'ctrl'),
                                         ('move_absolute', 600, 300), ('key_up', 'ctrl')])

    def test_timely_click_records_prepress_time_and_releases(self):
        clock, backend, checks = Clock(), FakeBackend(), []
        io = BoundedInput(backend, lambda: clock.now, clock.sleep)
        io.click(before_press=lambda: checks.append(self.state().require_current(clock.now)))
        self.assertEqual(backend.events, [('mouse_down', 'left'), ('mouse_up', 'left')])
        self.assertEqual(len(checks), 1)
        self.assertEqual(checks[0]['checked_game_clock'], 100.)
        self.assertEqual(io.held, [])


if __name__ == '__main__':
    unittest.main()
