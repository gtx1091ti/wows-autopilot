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

    def test_without_hooks_escape_remains(self):
        clock = Clock()
        with mock.patch('time.monotonic', clock):
            module, daemon = self.daemon(clock)
            daemon.operator = None
            clock.now += 5
            self.assertIsNone(daemon.outside_intervention({'in_battle': False}))


if __name__ == '__main__':
    unittest.main()
