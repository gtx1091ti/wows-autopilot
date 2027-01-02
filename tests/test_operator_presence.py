import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wows_autopilot.operator_presence import (LLMHF_INJECTED, LLMHF_LOWER_IL_INJECTED, OperatorInput, auto_task_stop,
                                              mouse_interaction)


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class ClassificationTest(unittest.TestCase):
    def test_operator_clicks_are_interactions(self):
        self.assertEqual(mouse_interaction(0x201, 0), 'left_click')
        self.assertEqual(mouse_interaction(0x204, 0), 'right_click')
        self.assertIsNone(mouse_interaction(0x20A, 0))                # wheel is not a click

    def test_injected_clicks_releases_wheel_and_movement_are_not(self):
        self.assertIsNone(mouse_interaction(0x201, LLMHF_INJECTED))
        self.assertIsNone(mouse_interaction(0x201, LLMHF_LOWER_IL_INJECTED))
        self.assertIsNone(mouse_interaction(0x202, 0))                # button up
        self.assertIsNone(mouse_interaction(0x200, 0))                # movement


class OperatorInputTest(unittest.TestCase):
    def test_since_reports_only_later_interactions(self):
        clock = Clock()
        watch = OperatorInput(clock=clock)
        self.assertIsNone(watch.since(0))
        watch.record('left_click', (10, 20))
        self.assertEqual(watch.since(99)['kind'], 'left_click')
        self.assertIsNone(watch.since(100.5))
        clock.now = 101
        watch.record('right_click', (3, 4))
        self.assertEqual(watch.since(100.5), {'at': 101, 'kind': 'right_click', 'detail': (3, 4)})

    def test_auto_task_stop(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertIsNone(auto_task_stop(root))
            (root/'output').mkdir()
            (root/'output/auto-task-stop.json').write_text(json.dumps({'reason': 'x', 'operator_intervention': {'input': 'left_click'}}))
            self.assertEqual(auto_task_stop(root)['operator_intervention'], {'input': 'left_click'})


class QueueAttemptResolutionTest(unittest.TestCase):
    def test_reserved_queue_click_is_resolved_only_by_an_operator_intervention(self):
        from tools import run_asymmetric_battle as run
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'output').mkdir()
            with mock.patch.object(run, 'ROOT', root), mock.patch.dict(os.environ, {'WOWS_AUTO_TASK': '1'}):
                self.assertIsNone(run.operator_intervention())
                (root/'output/auto-task-stop.json').write_text(json.dumps({'reason': 'no task'}))
                self.assertIsNone(run.operator_intervention())
                (root/'output/auto-task-stop.json').write_text(
                    json.dumps({'reason': 'x', 'operator_intervention': {'input': 'left_click', 'phase': 'next_battle'}}))
                intervention = run.operator_intervention()
                self.assertEqual(intervention['input'], 'left_click')
            with mock.patch.dict(os.environ, {'WOWS_AUTO_TASK': ''}), mock.patch.object(run, 'ROOT', root):
                self.assertIsNone(run.operator_intervention())   # manual runs never resolve a reserved click
            attempt = root/'port-queue-attempt.json'
            attempt.write_text(json.dumps({'capture_id': 'c', 'point': [1, 2], 'state': 'reserved'}))
            resolved = run.resolve_queue_attempt(attempt, intervention)
            self.assertFalse(attempt.exists())
            record = json.loads(resolved.read_text(encoding='utf8'))
            self.assertEqual(record['state'], 'resolved_operator_intervention')
            self.assertEqual(record['operator_intervention']['input'], 'left_click')


class DaemonInterventionTest(unittest.TestCase):
    def daemon(self, clock):
        from tools import auto_task_daemon as module
        daemon = object.__new__(module.Daemon)
        daemon.operator = OperatorInput(clock=clock)
        daemon.child_kind = None
        daemon.outside_since = None
        daemon.task_started_at = clock()
        return module, daemon

    def test_click_in_port_interrupts_after_the_start_grace(self):
        clock = Clock()
        with mock.patch('time.monotonic', clock):
            module, daemon = self.daemon(clock)
            daemon.operator.record('left_click', (1, 1))          # the click that started the task
            self.assertIsNone(daemon.outside_intervention({'in_battle': False}))
            clock.now += 3
            self.assertIsNone(daemon.outside_intervention({'in_battle': False}))
            daemon.operator.record('left_click', (300, 40))
            found = daemon.outside_intervention({'in_battle': False})
            self.assertEqual((found['input'], found['phase']), ('left_click', 'port'))

    def test_battle_input_is_left_to_the_runner(self):
        clock = Clock()
        with mock.patch('time.monotonic', clock):
            module, daemon = self.daemon(clock)
            daemon.child_kind = 'next_battle'
            clock.now += 5
            daemon.operator.record('left_click', (900, 500))     # a click inside the battle
            self.assertIsNone(daemon.outside_intervention({'in_battle': True}))
            clock.now += .5                                       # battle over: last-moment input is not counted
            self.assertIsNone(daemon.outside_intervention({'in_battle': False}))
            clock.now += 2
            daemon.operator.record('right_click', (5, 5))
            self.assertEqual(daemon.outside_intervention({'in_battle': False})['phase'], 'next_battle')

    def test_post_battle_screens_count_as_outside(self):
        clock = Clock()
        with mock.patch('time.monotonic', clock):
            module, daemon = self.daemon(clock)
            daemon.child_kind = 'dead_exit'
            self.assertIsNone(daemon.outside_intervention({'in_battle': True}))
            clock.now += 2
            daemon.operator.record('left_click', (5, 5))
            self.assertEqual(daemon.outside_intervention({'in_battle': True})['phase'], 'dead_exit')

    def test_missing_mouse_hook_does_not_fabricate_an_intervention(self):
        clock = Clock()
        with mock.patch('time.monotonic', clock):
            module, daemon = self.daemon(clock)
            daemon.operator = None
            clock.now += 5
            self.assertIsNone(daemon.outside_intervention({'in_battle': False}))


class TaskHotkeyTests(unittest.TestCase):
    def setUp(self):
        from tools import auto_task_daemon as module
        self.module=module
        with mock.patch.object(module.threading,'Thread'),mock.patch.object(module,'OperatorInput'):
            self.daemon=module.Daemon()
        d=self.daemon
        d.session='g'
        d.note=mock.Mock()
        d.start_task(dict(count=2,exit_when_done=True),'window')
        d.child_kind='next_battle'
        self.state=dict(session='g',in_battle=False,battle_seq=0,guard=False)
        self.down=set()
        self.user=mock.Mock()
        self.user.GetForegroundWindow.return_value=123
        self.user.GetAsyncKeyState.side_effect=lambda vk:0x8000 if vk in self.down else 0
        for name,func in [('read_json',lambda _:self.state),('record',mock.Mock())]:
            patcher=mock.patch.object(module,name,func)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher=mock.patch.object(module.PortFlow,'installed',return_value=None)
        self.installed=patcher.start()
        self.addCleanup(patcher.stop)

    def poll(self,*keys):
        self.down=set(keys)
        d=self.daemon
        d.stop_keys.poll(self.user,d.task is not None or d.pending_start is not None,d.outside_play)
        d.consume_stop_key()

    def test_insert_toggles_but_never_rearms_the_next_match(self):
        from wows_autopilot.operator_control import OperatorControl,TOGGLE_VK
        from wows_autopilot.operator_presence import INSERT_VK
        self.assertEqual(TOGGLE_VK,INSERT_VK)
        d=self.daemon
        self.state.update(in_battle=True,battle_seq=1)
        control=OperatorControl(123,user=self.user,show_badge=False)
        for expected in (True,False,True):
            self.poll()
            control.poll_hotkey()
            self.poll(TOGGLE_VK)
            self.assertTrue(control.poll_hotkey())
            self.assertEqual(control.manual,expected)
            self.assertIsNotNone(d.task)
            self.assertTrue(d.task['stop_after_battle'])
            self.assertFalse(d.task['exit_when_done'])
            self.assertIn('本局后停止',d.card_status(self.state))
        self.assertEqual(sum(c.args[0]=='stop_after_battle' for c in d.note.call_args_list),1)
        self.state['in_battle']=False
        self.poll(TOGGLE_VK)
        self.assertIsNotNone(d.task)
        self.poll()
        self.poll(TOGGLE_VK)
        self.assertIsNone(d.task)
        self.assertIn('Insert',d.result)
        self.assertIsNone(d.closing)

    def finish_child(self,completion,*,source=None,code=0):
        d=self.daemon
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(self.module,'STOP',Path(folder)/'stop'):
            d.child=mock.Mock(pid=42)
            d.child.poll.return_value=code
            d.child_log=Path(folder)/'finish.log'
            toggles=[dict(source=source,manual=v) for v in (True,False)] if source else []
            d.child_log.write_text(json.dumps(dict(completion=completion,operator_control=dict(
                manual=False,toggles=toggles)))+'\n{"verified_replay_frames":120}',encoding='utf8')
            d.reap(self.state)

    def test_any_insert_prevents_exit_menu_requeue_and_auto_close(self):
        d=self.daemon
        for limit in (0,1,5):
            for n,completion in enumerate(('own_ship_destroyed','battle_inactive_outcome_unverified')):
                with self.subTest(limit=limit,completion=completion):
                    self.poll()
                    # Each round starts the plan over instead of continuing the stopped one.
                    settings=dict(count=limit,exit_when_done=True,restart_token=n)
                    d.start_task(settings,'window')
                    self.state.update(in_battle=True,battle_seq=7)
                    d.battle_key=('g',7)
                    d.child_kind='next_battle'
                    self.poll(0x2D)
                    self.poll()
                    self.poll(0x2D)
                    self.assertEqual(d.task['completed'],0)
                    self.assertEqual(d.task['count'],max(1,limit))
                    self.assertTrue(d.task['stop_after_battle'])
                    self.assertTrue(settings['exit_when_done'])
                    self.state['in_battle']=completion=='own_ship_destroyed'
                    self.finish_child(completion)
                    self.assertIsNone(d.task)
                    self.assertIsNone(d.dead_exit)
                    self.assertIsNone(d.closing)
                    self.assertEqual(d.counted,{('g',7)})
                    self.assertIsNone(d.pending_start)
                    self.assertIn('Insert',d.result)
                    d.start_task(settings,'window')
                    self.assertFalse(d.task['stop_after_battle'])
                    self.assertTrue(d.task['exit_when_done'])

    def test_short_press_in_child_report_alone_also_stops_at_end(self):
        d=self.daemon
        d.start_task(dict(count=0),'window')
        self.assertEqual(d.task['count'],1)
        d.child_kind='take_over'
        d.battle_key=('g',3)
        self.finish_child('own_ship_destroyed',source='hotkey')
        self.assertIsNone(d.task)
        self.assertIsNone(d.dead_exit)
        d.note.assert_any_call('stop_after_battle',source='controller_receipt')

    def test_insert_in_another_application_does_not_shorten_an_active_match_task(self):
        d=self.daemon
        self.state.update(in_battle=True,battle_seq=3)
        d.play_hwnd=123
        flow=mock.Mock()
        flow.read.return_value=({'battle_serial':3},{'phase':'alive'})
        for observer in (None,flow):
            self.installed.return_value=observer
            self.poll()
            with mock.patch.object(self.module.user,'GetForegroundWindow',return_value=456):
                self.poll(0x2D)
            self.assertFalse(d.task['stop_after_battle'])
        self.poll()
        with mock.patch.object(self.module.user,'GetForegroundWindow',return_value=123):
            self.poll(0x2D)
        self.assertTrue(d.task['stop_after_battle'])

    def test_no_controller_restart_after_intervention_and_failure(self):
        d=self.daemon
        self.state.update(in_battle=True,battle_seq=5)
        self.poll(0x2D)
        self.finish_child(None,code=1)
        self.assertIsNone(d.task)
        self.assertIsNone(d.closing)

    def test_without_insert_normal_continuation_is_kept(self):
        d=self.daemon
        d.battle_key=('g',1)
        self.state.update(in_battle=True,battle_seq=1)
        self.finish_child('own_ship_destroyed',source='badge_click')
        self.assertIsNotNone(d.task)
        self.assertEqual(d.dead_exit,d.battle_key)
        self.assertEqual(d.task['completed'],1)

    def test_insert_stops_port_queue_and_spectator_menu_without_a_grace_period(self):
        from wows_autopilot.operator_presence import INSERT_VK
        d=self.daemon
        for kind in (None,'next_battle','results_exit','dead_exit'):
            self.poll()
            d.start_task(dict(count=1),'window')
            d.child_kind=kind
            d.exit_origin=('g',1)
            self.state.update(battle_seq=1,in_battle=kind=='dead_exit')
            d.request_stop=mock.Mock()
            self.poll(INSERT_VK)
            self.assertIsNone(d.task)
            self.assertEqual(d.request_stop.call_args.kwargs['intervention']['input'],'insert')

    def test_pending_start_can_be_cancelled_and_f12_is_always_a_stop(self):
        d=self.daemon
        d.task=None
        d.pending_start=(100,'window')
        self.poll(0x2D)
        self.assertIsNone(d.pending_start)
        d.start_task(dict(count=2),'window')
        self.poll(0x2D)
        self.assertIsNotNone(d.task)
        self.state.update(in_battle=True,battle_seq=1)
        self.poll(0x7B)
        self.assertIsNone(d.task)
        self.assertIn('F12',d.result)

    def test_escape_never_stops_task_even_if_named_in_child_output(self):
        d=self.daemon
        for kind in ('dead_exit','results_exit','next_battle','take_over'):
            d.child_kind=kind
            self.poll(0x1B)
            self.assertIsNotNone(d.task)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(self.module,'STOP',Path(tmp)/'stop'):
            d.child=mock.Mock(pid=1)
            d.child.poll.return_value=0
            d.child_log=Path(tmp)/'child.log'
            d.child_log.write_text('Escape in diagnostic text',encoding='utf8')
            d.reap(self.state)
        self.assertIsNotNone(d.task)
        self.assertFalse(d.stop_keys.signal.is_set())
        self.assertGreater(d.next_launch,0)

    def test_pending_continuation_stops_only_before_the_new_battle(self):
        d=self.daemon
        self.state.update(in_battle=True,battle_seq=1)
        d.continuation=mock.Mock(key=('g',1))
        self.assertTrue(d.outside_play())
        self.state.update(battle_seq=2)
        self.assertFalse(d.outside_play())
        d.last_play_state=dict(self.state)
        self.state=None
        self.assertFalse(d.outside_play())

    def test_spectator_handoff_during_replay_finalization_and_respawn(self):
        self.state.update(in_battle=True,battle_seq=5)
        flow=self.installed.return_value=mock.Mock()
        for serial,phase,expected in ((5,'respawning',False),(4,'sunk',False),
                                       (5,'sunk',True),(5,'battle_ended',True)):
            flow.read.return_value=({'battle_serial':serial},{'phase':phase})
            self.assertEqual(self.daemon.outside_play(),expected)

    def test_pending_queue_stop_sends_one_real_stop_file_without_relaunch(self):
        d=self.daemon
        d.child=mock.Mock(pid=123)
        d.child.poll.return_value=None
        d.run_seen=d.halt_seen=0
        self.state.update(run_token=0,halt_token=0)
        d.state=mock.Mock(return_value=self.state)
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(self.module,'game_window',return_value=(123,1)), \
                mock.patch.object(self.module,'STOP',Path(folder)/'stop.json'),mock.patch.object(d,'launch') as launch:
            self.down={0x2D}
            d.stop_keys.poll(self.user,True,d.outside_play)
            d.step()
            stop=json.loads(self.module.STOP.read_bytes())
            self.assertEqual(stop['operator_intervention'],{'input':'insert','phase':'next_battle'})
            self.assertIsNone(d.task)
            self.assertIsNone(d.closing)
            launch.assert_not_called()


if __name__ == '__main__':
    unittest.main()
