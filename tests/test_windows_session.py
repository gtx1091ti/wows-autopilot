import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from wows_autopilot import windows_session as sessions


class SessionTests(unittest.TestCase):
    def test_session_affinity_fails_closed(self):
        for own, target, expected in ((1, 2, False), (2, 2, True), (None, None, False),
                                      (0, 0, False), (2, None, False)):
            with patch.object(sessions, 'session_of', side_effect=[own, target]):
                self.assertEqual(sessions.local_process(55), expected)

    def test_other_session_does_not_receive_launch_requests(self):
        with patch.object(sessions, 'session_of', return_value=2):
            for name in ('WorldOfWarships64.exe', 'wgc.exe', 'wgc_api.exe', 'WorldOfWarships.exe'):
                with self.assertRaisesRegex(RuntimeError, 'another Windows session'):
                    sessions.local_game_running(f'"{name}","43","Console","1","1,200 K"')
                with self.assertRaisesRegex(RuntimeError, 'unavailable'):
                    sessions.local_game_running(f'"{name}","43"')
            self.assertFalse(sessions.local_game_running('"wgc.exe","2","","2","1 K"'))
            self.assertTrue(sessions.local_game_running('"WorldOfWarships64.exe","7","","2","1 K"'))

    def test_process_list_is_checked_even_after_finding_local_client(self):
        with patch.object(sessions, 'session_of', return_value=4):
            local = '"WorldOfWarships64.exe","28456","","4","1 K"\n'
            self.assertEqual(sessions.local_game_pid(local), 28456)
            with self.assertRaisesRegex(RuntimeError, 'another Windows session'):
                sessions.local_game_pid(local + '"wgc.exe","11684","","2","1 K"')
            with self.assertRaisesRegex(RuntimeError, 'multiple local'):
                sessions.local_game_pid(local + local.replace('28456', '28457'))
            for pid in ('0', '', 'NaN'):
                with self.assertRaisesRegex(RuntimeError, 'PID'):
                    sessions.local_game_pid(local.replace('28456', pid))

    @unittest.skipUnless(os.name == 'nt', 'Windows process birth time')
    def test_process_creation_timestamp_is_in_unix_nanoseconds(self):
        started = sessions.process_start_ns(os.getpid())
        self.assertLessEqual(started, time.time_ns())
        self.assertLess(time.time_ns() - started, 24 * 3600 * 10**9)
        self.assertEqual(started, sessions.process_start_ns(os.getpid()))
        self.assertIsNone(sessions.process_start_ns(0))

    @unittest.skipUnless(os.name == 'nt', 'Windows shutdown guard')
    def test_delayed_exit_drops_stale_or_foreign_window(self):
        from tools import auto_task_daemon as daemon
        instance = daemon.Daemon.__new__(daemon.Daemon)
        with patch.object(daemon, 'user') as api, patch.object(daemon, 'local_process', return_value=False), \
             patch.object(daemon.subprocess, 'run') as terminate:
            def owner(hwnd, pid):
                pid._obj.value = 42
                return 1
            api.GetWindowThreadProcessId.side_effect = owner
            for prior in (42, 99):
                instance.closing = ((12, prior), -100.)
                instance.finish_closing()
                self.assertIsNone(instance.closing)
            terminate.assert_not_called()

    @unittest.skipUnless(os.name == 'nt', 'Windows window guard')
    def test_child_focus_guard_never_changes_global_timeout(self):
        from tools import auto_task_daemon as daemon
        def window_thread(hwnd, pid):
            if pid is not None:
                pid._obj.value = 42
            return 100
        api = Mock(GetWindowThreadProcessId=window_thread)
        api.GetForegroundWindow.return_value = 50
        api.IsIconic.return_value = False
        with patch.object(daemon, 'user', api), patch.object(daemon, 'kernel', SimpleNamespace(GetCurrentThreadId=lambda:100)), \
             patch.object(daemon, 'console_session', return_value=False), patch.object(daemon, 'local_process', return_value=True) as local:
            self.assertFalse(daemon.bring_to_front(12, 99))
            local.return_value = False
            self.assertFalse(daemon.bring_to_front(12, 42))
            api.SetForegroundWindow.assert_not_called()
            local.return_value = True
            self.assertTrue(daemon.bring_to_front(12, 42))
            api.SystemParametersInfoW.assert_not_called()
