"""New capture purpose against exact sandbox code, with fake API and clocks."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import test_telemetry_probe as fixtures


class FullBattleCaptureTests(unittest.TestCase):
    def configure(self, folder, *, purpose='full_battle_training', seconds=900, samples=1800, identity='full-test'):
        limits = {'id': identity, 'purpose': purpose, 'wall_seconds': seconds, 'samples': samples}
        (Path(folder)/'fields.json').write_text(json.dumps({'revision': identity, 'capture_limits': limits}))
        return limits

    def load(self, folder, battle=None):
        return fixtures.TelemetryProbeTests().load(folder, battle or NS(isBattleStarted=lambda: True))

    def test_full_capture_has_exact_wall_bound_even_with_frozen_game_clock(self):
        clock = [0.]
        with tempfile.TemporaryDirectory() as tmp, patch('time.monotonic', lambda: clock[0]):
            self.configure(tmp)
            scope = self.load(tmp)
            self.assertEqual(scope['CAPTURE_LIMITS'][0], {'id': 'full-test', 'purpose': 'full_battle_training',
                                                        'wall_seconds': 900, 'samples': 1800})
            first = (Path(tmp)/'snapshot.json').read_bytes()
            clock[0] = 899.99
            self.assertFalse(scope['capture_expired']())
            clock[0] = 900.
            scope['tick']()
            self.assertFalse(scope['ALIVE'][0])
            self.assertEqual((Path(tmp)/'snapshot.json').read_bytes(), first)
            self.assertEqual(json.loads((Path(tmp)/'paused-status.json').read_text())['reason'], 'capture_limit_reached')

    def test_full_sample_boundary_stops_before_an_extra_frame_and_cannot_restart(self):
        with tempfile.TemporaryDirectory() as tmp, patch('time.monotonic', lambda: 0.):
            self.configure(tmp)
            scope = self.load(tmp)
            scope['CAPTURE_SAMPLES'][0] = scope['SEQUENCE'][0] = 1799
            scope['snapshot']()
            self.assertEqual(scope['CAPTURE_SAMPLES'][0], 1800)
            self.assertFalse(scope['ALIVE'][0])
            final = (Path(tmp)/'snapshot.json').read_bytes()
            scope['snapshot']()
            self.assertEqual((Path(tmp)/'snapshot.json').read_bytes(), final)
            (Path(tmp)/'pause.json').unlink()
            restarted = self.load(tmp)
            self.assertFalse(restarted['ALIVE'][0])
            self.assertEqual(restarted['SEQUENCE'][0], 0)

    def test_full_limit_reconfiguration_can_only_tighten_not_extend_or_renew(self):
        clock = [0.]
        with tempfile.TemporaryDirectory() as tmp, patch('time.monotonic', lambda: clock[0]):
            self.configure(tmp, seconds=600, samples=1200)
            scope = self.load(tmp)
            clock[0] = 100.
            scope['configure_capture']({'id': 'full-test', 'purpose': 'full_battle_training',
                                        'wall_seconds': 900, 'samples': 1800})
            self.assertEqual(scope['CAPTURE_LIMITS'][0]['wall_seconds'], 600)
            self.assertEqual(scope['CAPTURE_LIMITS'][0]['samples'], 1200)
            self.assertEqual(scope['CAPTURE_STARTED'][0], 0.)
            clock[0] = 600.
            self.assertTrue(scope['capture_expired']())

    def test_active_short_capture_cannot_change_purpose_to_borrow_full_limits(self):
        for old in ('field_capture', 'static_aim_lab', 'moving_aim_lab'):
            with self.subTest(purpose=old), tempfile.TemporaryDirectory() as tmp, patch('time.monotonic', lambda: 0.):
                self.configure(tmp, purpose=old, seconds=90, samples=180)
                scope = self.load(tmp)
                scope['configure_capture']({'id': 'full-test', 'purpose': 'full_battle_training',
                                            'wall_seconds': 900, 'samples': 1800})
                self.assertFalse(scope['ALIVE'][0])
                self.assertEqual(json.loads((Path(tmp)/'paused-status.json').read_text())['reason'], 'capture_purpose_changed')

    def test_reloaded_used_short_capture_cannot_change_label_and_restart(self):
        with tempfile.TemporaryDirectory() as tmp, patch('time.monotonic', lambda: 0.):
            self.configure(tmp, purpose='moving_aim_lab', seconds=300, samples=600)
            scope = self.load(tmp)
            self.assertTrue(scope['ALIVE'][0])
            self.configure(tmp)
            restarted = self.load(tmp)
            self.assertFalse(restarted['ALIVE'][0])
            self.assertEqual(restarted['SEQUENCE'][0], 0)

    def test_unknown_and_over_budget_purposes_stop_before_sampling(self):
        cases = [('full_battle_training', 901, 1800), ('full_battle_training', 900, 1801),
                 ('moving_aim_lab', 301, 600), ('static_aim_lab', 300, 601),
                 ('field_capture', 91, 180), ('unknown', 900, 1800)]
        for purpose, seconds, samples in cases:
            with self.subTest(purpose=purpose, seconds=seconds, samples=samples), tempfile.TemporaryDirectory() as tmp:
                self.configure(tmp, purpose=purpose, seconds=seconds, samples=samples)
                scope = self.load(tmp)
                self.assertFalse(scope['ALIVE'][0])
                self.assertFalse((Path(tmp)/'snapshot.json').exists())

    def test_slow_full_capture_never_publishes_after_wall_deadline(self):
        clock = [0.]
        def slow():
            clock[0] = 901.
            return []
        with tempfile.TemporaryDirectory() as tmp, patch('time.monotonic', lambda: clock[0]):
            self.configure(tmp)
            scope = self.load(tmp, NS(isBattleStarted=lambda: True, getAllShips=slow))
            self.assertFalse(scope['ALIVE'][0])
            self.assertEqual(scope['CAPTURE_SAMPLES'][0], 0)
            self.assertFalse((Path(tmp)/'snapshot.json').exists())


if __name__ == '__main__':
    unittest.main()
