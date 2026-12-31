"""Windows session boundaries with synthetic mod heartbeats, no desktop input."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch


@unittest.skipUnless(os.name == 'nt', 'Windows service')
class ServiceSessions(unittest.TestCase):
    def setUp(self):
        from tools import auto_task_daemon as daemon
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.state = self.root/'auto-task.json'
        self.card = self.root/'auto-task-daemon.json'
        self.status = self.root/'output/status.json'
        self.status.parent.mkdir()
        self.born = time.time_ns() - 2_000_000_000
        self.window = Mock(return_value=(13, 77))
        self.pid_start = Mock(return_value=self.born)
        self.sole = Mock(return_value=True)
        self.clock = Mock(return_value=0.)
        self.daemon = daemon
        stack.enter_context(patch.multiple(daemon, STATE=self.state, CARD=self.card, STATUS=self.status,
                                          game_window=self.window, sole_client=self.sole,
                                          bound_game_window=Mock(return_value=True),
                                          process_start_ns=self.pid_start, user=Mock()))
        # Do not register the intervention watcher or input listeners.
        with patch.object(daemon.threading, 'Thread'), patch.object(daemon, 'OperatorInput'):
            self.service = daemon.Daemon()
        stack.enter_context(patch.object(daemon.time, 'monotonic', self.clock))
        self.service.start_task = Mock()

    def heartbeat(self, session='game-A', token=15, login=False, halt=0):
        from tests.controls_fixture import table
        self.state.write_text(json.dumps(dict(session=session, schema=3, at=time.time(), uptime=8,
                                              toggle_vk=45,battle_controls=table(),
                                              run_token=token, halt_token=halt, login_start=login)))

    def step(self, now):
        self.clock.return_value = now
        self.service.publish(*self.service.step())

    def test_without_local_window_does_not_consume_foreign_start_or_write_card(self):
        self.window.return_value = None
        self.heartbeat(login=True)
        self.step(0)
        self.heartbeat(token=16, login=True)
        self.step(3)
        self.assertIsNone(self.service.run_seen)
        self.assertIsNone(self.service.pending_start)
        self.assertFalse(self.card.exists())
        self.assertIsNone(json.loads(self.status.read_bytes())['mod_state'])
        self.window.return_value = (13, 77)
        self.heartbeat(session='local', token=5)
        self.step(5)
        self.step(7)
        self.service.start_task.assert_not_called()

    def test_new_client_ignores_recent_old_files_even_with_the_same_pid(self):
        self.heartbeat(login=True)
        self.step(0)
        self.assertIsNotNone(self.service.pending_start)
        self.pid_start.return_value = self.state.stat().st_mtime_ns + 1
        self.step(2)
        self.assertIsNone(self.service.pending_start)
        self.assertIsNone(self.service.session)
        self.service.start_task.assert_not_called()

    def test_session_change_rebaselines_persistent_tokens(self):
        self.heartbeat()
        self.step(0)
        self.heartbeat(token=17)
        self.step(1)
        self.heartbeat(session='game-B', token=8)
        self.step(3)
        self.step(4)
        self.service.start_task.assert_not_called()
        self.heartbeat(session='game-B', token=9)
        self.step(5)
        self.step(7)
        self.service.start_task.assert_called_once()
        self.assertEqual(self.service.start_task.call_args.args[1], 'window')

    def test_collision_at_dispatch_drops_pending_request(self):
        self.heartbeat(login=True)
        self.step(0)
        self.sole.return_value = False
        self.step(2)
        self.sole.return_value = True
        self.step(4)
        self.service.start_task.assert_not_called()

    def test_click_rejection_is_visible_and_never_replayed(self):
        self.heartbeat()
        self.step(0)
        self.heartbeat(token=16)
        self.step(1)
        self.daemon.bound_game_window.return_value=False
        self.step(2)
        self.assertIn('安装路径', self.service.result)
        self.daemon.bound_game_window.return_value=True
        self.step(3)
        self.service.start_task.assert_not_called()
        trace=self.status.with_name('auto-task-start.log')
        entries=[json.loads(x) for x in trace.read_text(encoding='utf8').splitlines()]
        request=self.service.request_id
        self.assertEqual([x['stage'] for x in entries if x['request']==request],
                         ['start_received','start_rejected'])
        self.assertIn('安装路径', json.loads(self.card.read_bytes())['status'])

    def test_successful_click_can_be_followed_through_battle_entry(self):
        self.heartbeat()
        self.step(0)
        self.heartbeat(token=16)
        self.step(.1)
        self.service.start_task.side_effect=lambda s,o:self.daemon.Daemon.start_task(self.service,s,o)
        self.service.maintain_foreground=Mock()
        self.service.outside_intervention=Mock(return_value=None)
        self.service.rebind=Mock(return_value=True)
        def launch(kind):
            self.service.child=Mock(pid=999)
            self.service.child_kind=kind
            self.service.note('launch',run=kind,pid=999)
        self.service.launch=launch
        self.service.reap=Mock()
        self.step(2)
        state=json.loads(self.state.read_bytes())
        state.update(in_battle=True,battle_seq=1)
        self.state.write_text(json.dumps(state))
        self.step(3)
        self.step(4)
        trace=self.status.with_name('auto-task-start.log')
        entries=[json.loads(x) for x in trace.read_bytes().splitlines()]
        actual=[x['stage'] for x in entries if x['request']==self.service.request_id]
        self.assertEqual(actual,['start_received','window_verified','task_start','launch','battle_entered'])

    def test_missing_ship_controls_blocks_before_task_and_never_launches(self):
        self.heartbeat()
        self.step(0)
        self.service.start_task.side_effect=lambda s,o:self.daemon.Daemon.start_task(self.service,s,o)
        self.service.launch=Mock()
        self.heartbeat(token=16)
        data=json.loads(self.state.read_bytes())
        data['battle_controls']['commands'].pop('CRUISE_ANGLE_LEFT')
        self.state.write_text(json.dumps(data))
        self.step(1)
        self.step(2)
        self.assertIsNone(self.service.task)
        self.assertIn('向左定舵',self.service.result)
        self.service.launch.assert_not_called()

    def test_no_foreground_cannot_wait_indefinitely_at_start(self):
        self.heartbeat()
        self.step(0)
        self.service.start_task.side_effect=lambda s,o:self.daemon.Daemon.start_task(self.service,s,o)
        self.service.maintain_foreground=Mock()
        self.service.outside_intervention=Mock(return_value=None)
        self.service.launch=Mock()
        self.daemon.user.GetForegroundWindow.return_value=99
        self.heartbeat(token=16)
        self.step(1)
        self.step(2)
        self.assertIn('前台',json.loads(self.card.read_bytes())['status'])
        self.step(33)
        self.assertIsNone(self.service.task)
        self.assertIn('超时',self.service.result)
        self.service.launch.assert_not_called()

    def test_pending_window_loss_cancels_with_diagnosis(self):
        self.heartbeat()
        self.step(0)
        self.heartbeat(token=16)
        self.step(.1)
        self.window.return_value=None
        self.step(.2)
        self.assertIsNone(self.service.pending_start)
        self.assertIn('窗口',self.service.result)
        self.window.return_value=(13,77)
        self.step(3)
        self.service.start_task.assert_not_called()

    def test_local_login_start_and_explicit_stop(self):
        self.heartbeat(login=True)
        self.step(0)
        self.step(2)
        self.service.start_task.assert_called_once()
        self.assertEqual(self.service.start_task.call_args.args[1], 'login')
        self.heartbeat(token=20, login=True)
        self.step(3)
        self.heartbeat(token=20, login=True, halt=1)
        self.step(3.5)
        self.step(5)
        self.service.start_task.assert_called_once()

    def reconnect(self):
        with patch.object(self.daemon.threading, 'Thread'), patch.object(self.daemon, 'OperatorInput'):
            self.service = self.daemon.Daemon()
        self.service.start_task = Mock()

    def test_login_claim_survives_crash_before_dispatch_and_mod_reload(self):
        self.heartbeat(login=True)
        self.step(0)
        self.assertIsNotNone(self.service.pending_start)
        self.reconnect()
        self.step(1)
        self.heartbeat(session='reloaded', login=True)
        self.step(2)
        self.step(5)
        self.service.start_task.assert_not_called()
        self.heartbeat(session='reloaded', login=True, token=16)
        self.step(6)
        self.step(8)
        self.service.start_task.assert_called_once()
        self.assertEqual(self.service.start_task.call_args.args[1], 'window')

    def test_stop_then_restart_does_not_rearm_login_or_previous_click(self):
        self.heartbeat(login=True)
        self.step(0)
        self.heartbeat(login=True, halt=1, token=20)
        self.step(.2)
        self.reconnect()
        self.step(2)
        self.step(5)
        self.service.start_task.assert_not_called()
        self.pid_start.return_value += 1000
        self.heartbeat(session='new',login=True)
        self.step(6)
        self.step(8)
        self.service.start_task.assert_called_once()

    def test_queued_battle_recovery_is_display_only(self):
        self.heartbeat(login=True)
        self.step(0)
        self.service.task = dict(completed=2,count=5)
        self.service.save_progress()
        self.reconnect()
        self.step(2)
        self.step(5)
        card=json.loads(self.card.read_bytes())
        self.assertEqual(card['completed'],2)
        self.assertIn('2/5',card['status'])
        self.assertFalse(card['running'])
        self.service.start_task.assert_not_called()

    def test_delayed_preference_tokens_are_not_new_clicks_after_restart(self):
        self.heartbeat(login=True)
        self.step(0)
        self.reconnect()
        self.heartbeat(token=0)
        self.state.write_text(json.dumps(dict(json.loads(self.state.read_bytes()),prefs_ready=False)))
        self.step(2)
        self.heartbeat(token=22,login=True)
        self.step(3)
        self.step(5)
        self.service.start_task.assert_not_called()
        self.heartbeat(token=23,login=True)
        self.step(6)
        self.step(8)
        self.service.start_task.assert_called_once()

    def test_corrupt_checkpoint_fails_closed(self):
        self.status.with_name('duty-checkpoint.json').write_bytes(b'{')
        self.heartbeat(login=True)
        self.step(0)
        self.step(3)
        self.service.start_task.assert_not_called()

    def test_hotkey_during_pref_loading_blocks_login(self):
        self.heartbeat(login=True)
        self.state.write_text(json.dumps(dict(json.loads(self.state.read_bytes()),prefs_ready=False)))
        with patch.object(self.service.stop_keys,'consume',return_value='F12'),patch.object(self.daemon,'record'):
            self.step(0)
        self.heartbeat(login=True)
        self.step(1)
        self.step(3)
        self.service.start_task.assert_not_called()

    def test_conflicting_writers_never_attach(self):
        self.sole.return_value = False
        self.heartbeat(login=True)
        self.step(0)
        self.step(4)
        self.assertFalse(self.card.exists())
        self.service.start_task.assert_not_called()


@unittest.skipUnless(os.name == 'nt', 'Windows byte-range locks')
class PortableWriter(unittest.TestCase):
    def test_duplicate_logon_preserves_log_and_solver_lock(self):
        import msvcrt
        import portable_service as service
        with tempfile.TemporaryDirectory() as temp, patch.object(service, 'ROOT', Path(temp)):
            out = Path(temp)/'output'
            out.mkdir()
            lock = out/'service.lock'
            log = out/'portable-service.log'
            lock.write_bytes(b'{}')

            def owner(*args, **kwargs):
                kwargs['stdout'].write(b'first login')
                kwargs['stdout'].flush()
                with lock.open('a+b') as solver:
                    msvcrt.locking(solver.fileno(), msvcrt.LK_NBLCK, 1)
                    self.assertEqual(service.start(), 0)
                    self.assertEqual(log.read_bytes(), b'first login')
                return 0

            with patch.object(service.subprocess, 'call', side_effect=owner) as run:
                self.assertEqual(service.start(), 0)
                run.assert_called_once()
                self.assertEqual(lock.read_bytes(), b'{}')
                run.side_effect = None
                run.return_value = 0
                self.assertEqual(service.start(), 0)
                self.assertEqual(run.call_count, 2)
