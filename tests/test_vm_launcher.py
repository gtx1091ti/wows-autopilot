import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch
from tools import launch_vm_client as client


class LauncherTest(unittest.TestCase):
    def test_recorded_wgc_labels_ignore_install(self):
        labels=[('asia',.902,1480,44),('warships',.9672,174,240),('开始',.7638,150,374),
                ('您正在运行最新的游戏版本',.9368,160,420),('安装',.999,90,484)]
        self.assertEqual(client.start_point(labels,1536,864),(150,374))
        for i in range(4):
            self.assertIsNone(client.start_point(labels[:i]+labels[i+1:],1536,864))
        self.assertIsNone(client.start_point(labels+[('play',.95,170,390)],1536,864))

    def test_running_client_does_not_open_launcher(self):
        with patch.object(client,'idle'),patch.object(client,'running',return_value=True),patch.object(client.subprocess,'Popen') as start:
            client.run()
            start.assert_not_called()

    def test_idle_status_from_console_does_not_authorize_a_child_launch(self):
        with patch.object(client.Path, 'cwd', return_value=client.ROOT), \
                patch.object(client.Path, 'read_bytes', return_value=b'{"daemon_pid":77,"task":null}'), \
                patch('wows_autopilot.windows_session.local_process', return_value=False) as local, \
                patch.object(client.subprocess, 'Popen') as start, \
                patch.object(client, 'user', create=True) as api:
            with self.assertRaisesRegex(RuntimeError, 'daemon in this Windows session'):
                client.run()
            local.assert_called_once_with(77)
            start.assert_not_called()
            api.GetAsyncKeyState.assert_not_called()


class StartupChecks(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.game = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.probe = self.game / 'TelemetryProbe'
        self.probe.mkdir()
        self.status = self.game / 'AutoTask' / 'auto-task.json'
        self.status.parent.mkdir()
        self.status.write_text(json.dumps({'at': time.time(), 'in_battle': False}))
        (self.probe / 'paused-status.json').write_text('{"state":"paused"}')
        (self.probe / 'pause.json').touch()
        self.started = time.time_ns() - 5_000_000_000
        self.api = Mock()
        self.api.GetForegroundWindow.return_value = 12
        self.queue = Mock()
        self.window = Mock(return_value=(12, 16788))
        self.run = Mock()
        stack.enter_context(patch.dict(sys.modules, {'tools.queue_asymmetric_port': self.queue}))
        stack.enter_context(patch.multiple(client, GAME=self.game, PROBE=self.probe,
                                          user=self.api, game_window=self.window, create=True))
        stack.enter_context(patch.object(client, 'idle'))
        stack.enter_context(patch.object(client, 'running', return_value=16788))
        stack.enter_context(patch.object(client.subprocess, 'run', self.run))
        stack.enter_context(patch.object(client.subprocess, 'CREATE_NO_WINDOW', 0, create=True))
        stack.enter_context(patch('wows_autopilot.windows_session.local_process', return_value=True))
        self.birth = stack.enter_context(patch('wows_autopilot.windows_session.process_start_ns',
                                                return_value=self.started))

    def report(self, pid):
        folder = self.game / 'Reports' / f'{pid}_26-12-14-01_50_57_165'
        folder.mkdir(parents=True)
        path = folder / 'WorldOfWarships64-2026-12-14_01-50-57.crash'
        path.write_bytes(b'Message:\r\nInterface::enumerateDevices: No fullscreen display modes were detected!\r\n')
        return path

    def test_error_dialog_never_binds_even_with_apparently_valid_status(self):
        self.report(16788)
        with self.assertRaisesRegex(RuntimeError, 'D3D11 display enumeration'):
            client.ensure_port(16788)
        self.run.assert_not_called()
        self.queue.return_only.assert_not_called()

    def test_previous_report_and_other_pids_do_not_block_normal_port(self):
        prior = self.report(16788)
        os.utime(prior, ns=(self.started - 1_000_000,)*2)
        self.report(167880)
        self.report(28456)
        client.ensure_port(16788)
        self.assertEqual(self.run.call_count, 2)
        self.queue.return_only.assert_called_once_with(self.probe, timeout=90)

    def test_stale_files_and_other_window_do_not_authorize_port(self):
        for path in (self.status, self.probe/'paused-status.json', None):
            with self.subTest(path=path):
                if path:
                    os.utime(path, ns=(self.started - 1_000_000,)*2)
                else:
                    self.window.return_value = (12, 88)
                with patch.object(client.time, 'monotonic', side_effect=[0, 1, 200]), \
                        patch.object(client.time, 'sleep'), self.assertRaises(TimeoutError):
                    client.ensure_port(16788)
                if path:
                    os.utime(path)
        self.run.assert_not_called()
        self.queue.return_only.assert_not_called()

    def test_reused_pid_after_verification_does_not_reach_port_actions(self):
        self.birth.side_effect = [self.started]*3 + [self.started+1]
        with self.assertRaisesRegex(RuntimeError, 'client changed'):
            client.ensure_port(16788)
        self.assertEqual(self.run.call_count, 2)
        self.queue.return_only.assert_not_called()

    def test_error_report_appearing_during_verification_stops_port_actions(self):
        self.run.side_effect = lambda *a, **kw: self.report(16788) if self.run.call_count == 2 else None
        with self.assertRaisesRegex(RuntimeError, 'D3D11'):
            client.ensure_port(16788)
        self.queue.return_only.assert_not_called()

    def test_window_changes_after_verification(self):
        self.window.side_effect = [(12, 16788), (12, 16788), (13, 16788)]
        with self.assertRaisesRegex(RuntimeError, 'client changed'):
            client.ensure_port(16788)
        self.queue.return_only.assert_not_called()

