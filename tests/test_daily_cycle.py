import unittest

from wows_autopilot.daily_cycle import CaptureStamp, DailyCycle


def panel(xp=3240):
    return dict(phase='daily_panel', daily_xp=xp, daily_goal=37000, daily_thresholds=[2000, 12500, 37000])


def port(remaining=9260):
    return dict(phase='port', ship='Schlieffen', mode='asymmetric', next_box_remaining=remaining)


class DailyCycleTests(unittest.TestCase):
    def setUp(self):
        self.cycle = DailyCycle()

    def send(self, parsed, time, frame=None, ready=True, scope='account-a', now=None):
        stamp = CaptureStamp('run-a', frame or str(time), time, scope)
        return self.cycle.decide(parsed, stamp, time if now is None else now, combat_ready=ready).operation

    def receipt(self, xp=3240):
        self.assertEqual(self.send(panel(xp), 1), 'observe_again')
        self.assertEqual(self.send(panel(xp), 2), 'return_port')

    def test_two_captures_then_consistent_sidebar_permit_queue(self):
        self.receipt()
        self.assertEqual(self.send(port(), 3), 'queue')

    def test_combat_readiness_is_not_inferred_from_ocr(self):
        self.receipt()
        self.assertEqual(self.send(port(), 3, ready=False), 'combat_not_ready')

    def test_identical_capture_cannot_self_confirm(self):
        self.assertEqual(self.send(panel(), 1, 'same'), 'observe_again')
        self.assertEqual(self.send(panel(), 2, 'same'), 'hold')
        self.assertIsNone(self.cycle.receipt)

    def test_disagreeing_readings_need_new_consensus(self):
        self.send(panel(), 1)
        self.assertEqual(self.send(panel(32400), 2), 'observe_again')
        self.assertIsNone(self.cycle.receipt)
        self.assertEqual(self.send(panel(), 3), 'observe_again')

    def test_long_gap_between_captures_is_not_confirmation(self):
        self.send(panel(), 1)
        self.assertEqual(self.send(panel(), 10), 'observe_again')

    def test_ocr_finish_time_cannot_refresh_old_capture(self):
        self.assertEqual(self.send(panel(), 1, now=5), 'hold')

    def test_old_receipt_never_stops_new_session(self):
        self.receipt(37000)
        self.assertEqual(self.send(port(None), 20), 'read_daily_progress')

    def test_account_switch_invalidates_receipt(self):
        self.receipt()
        self.assertEqual(self.send(port(), 3, scope='account-b'), 'read_daily_progress')

    def test_each_battle_and_queue_attempt_invalidates_progress(self):
        for phase in ('queue', 'loading', 'battle', 'dead', 'results', 'disconnected'):
            with self.subTest(phase=phase):
                self.setUp()
                self.receipt()
                self.send({'phase': phase}, 3)
                self.assertEqual(self.send(port(), 4), 'read_daily_progress')
        self.setUp()
        self.receipt()
        self.cycle.queue_submitted()
        self.assertEqual(self.send(port(), 3), 'read_daily_progress')

    def test_sidebar_change_forces_reread_including_reset_after_completion(self):
        self.receipt(37000)
        self.assertEqual(self.send(port(2000), 3), 'read_daily_progress')

    def test_threshold_reached_stops_instead_of_requeue(self):
        self.receipt(37000)
        self.assertEqual(self.send(port(None), 3), 'stop')

    def test_first_milestone_does_not_stop_third_box_task(self):
        self.receipt(2000)
        self.assertEqual(self.send(port(10500), 3), 'queue')

    def test_invalid_thresholds_and_missing_data_rejected(self):
        for update in ({'daily_xp': None}, {'daily_goal': 12500}, {'daily_xp': True},
                       {'daily_thresholds': [2000, 12500, 12500]}):
            self.assertEqual(self.send(dict(panel(), **update), self.cycle.last_capture + 1 if self.cycle.last_capture > 0 else 1), 'observe_again')


if __name__ == '__main__':
    unittest.main()
