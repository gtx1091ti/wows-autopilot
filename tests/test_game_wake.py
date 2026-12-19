"""No actual registrations, game starts, or desktop input."""
from contextlib import ExitStack
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


@unittest.skipUnless(os.name == 'nt', 'Windows game wake')
class WakeTests(unittest.TestCase):
    def setUp(self):
        import portable_service as service
        self.s = service
        scope = ExitStack()
        self.addCleanup(scope.close)
        self.root = Path(scope.enter_context(tempfile.TemporaryDirectory()))/'WoWSAutopilot'
        (self.root/'output').mkdir(parents=True)
        scope.enter_context(patch.object(service, 'ROOT', self.root))
        self.owner = scope.enter_context(patch.object(service, '_start_owner', return_value=0))
        self.enabled = scope.enter_context(patch.object(service, 'wake_enabled', return_value=True))
        self.read_client = service.wake_client
        self.client = scope.enter_context(patch.object(service, 'wake_client', return_value=(123, 456)))

    def test_missing_service_and_double_wake(self):
        def started():
            self.assertEqual(self.s.wake(), 0)
            self.assertEqual(self.s.start(), 0)
            return 0
        self.owner.side_effect = started
        self.assertEqual(self.s.wake(), 0)
        self.owner.assert_called_once()

    def test_running_start_cmd_does_not_even_scan_game(self):
        import msvcrt
        with (self.root/'output/service.lock').open('a+b') as owner:
            msvcrt.locking(owner.fileno(), msvcrt.LK_NBLCK, 1)
            self.assertEqual(self.s.wake(), 0)
        self.client.assert_not_called()
        self.owner.assert_not_called()

    def test_shutdown_disable_or_replaced_client(self):
        self.enabled.return_value = False
        self.s.wake()
        self.client.assert_not_called()
        self.enabled.return_value = True
        self.client.side_effect = [None, (7,1), (7,2), (7,2), None]
        for _ in range(3):
            self.s.wake()
        self.enabled.side_effect = [True, False]
        self.client.side_effect = None
        self.s.wake()
        self.owner.assert_not_called()

    def test_game_path_and_session(self):
        self.client.side_effect = self.read_client
        from solver import BUILD
        game = self.root.parent/'bin'/BUILD/'bin64/WorldOfWarships64.exe'
        with (patch('wows_autopilot.windows_session.session_of', return_value=1),
              patch('wows_autopilot.windows_session.process_start_ns', return_value=777),
              patch('tools.auto_task_daemon.process_path',return_value=str(game)) as exe,
              patch.object(self.s.subprocess, 'check_output') as data):
            row = b'"WorldOfWarships64.exe","23","Console","1","4096"'
            for invalid in (row.replace(b'"1"', b'"2"'), row+b'\n'+row.replace(b'23',b'24')):
                data.return_value = invalid
                self.assertEqual(self.s.wake(), 1)
            data.return_value = row
            exe.return_value = str(game.parent.parent/game.name)
            self.s.wake()
            self.owner.assert_not_called()
            exe.return_value = str(game)
            self.assertEqual(self.s.wake(),0)
            self.owner.assert_called_once()
