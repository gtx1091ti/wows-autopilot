"""Exercise the game heartbeat and the controller with no desktop input."""
from datetime import datetime
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock,patch

from tools import auto_task_daemon as daemon


class TaskHeartbeatTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.path=self.root/'auto-task.json'
        with patch.object(daemon.threading,'Thread'),patch.object(daemon,'OperatorInput'):
            self.owner=daemon.Daemon()
        self.owner.note=Mock()
        self.owner.start_task(dict(count=5),'test')

    def test_mod_does_not_truncate_the_last_heartbeat_if_encoding_fails(self):
        utils=NS(getModDir=lambda:str(self.root),timeNowUTC=lambda:datetime(2026,12,14),
                 getTimeFromGameStart=lambda:12.,jsonEncode=json.dumps)
        mod=runpy.run_path(str(Path(__file__).resolve().parents[1]/'sandbox/AutoTask/Main.py'),
            init_globals=dict(utils=utils,constants=NS(UiComponents=NS(userPrefs='prefs')),
                events=NS(),callbacks=NS(perTick=lambda cb:1),
                dataHub=NS(getSingleEntity=lambda key:None)))['instance']
        original=self.path.read_bytes()
        self.assertEqual(json.loads(original)['schema'],3)
        utils.jsonEncode=Mock(side_effect=ValueError('failed to encode'))
        with self.assertRaises(ValueError):mod.write()
        self.assertEqual(self.path.read_bytes(),original)

    def test_torn_read_is_replaced_by_a_fresh_read_not_cached_state(self):
        for partial in (b'',b'{"session":',b'{"text":"\xe5'):
            self.path.write_bytes(partial)
            self.owner.last_play_state={'session':'old'}
            fresh={'schema':3,'session':'current','in_battle':True,'halt_token':8}
            with patch.object(daemon.time,'sleep',side_effect=lambda _:self.path.write_text(json.dumps(fresh))) as wait:
                result=self.owner.read_heartbeat(lambda:daemon.read_json(self.path))
            self.assertEqual(result,fresh)
            wait.assert_called_once_with(.004)
            self.assertIsNotNone(self.owner.task)

    def test_permanent_failure_is_bounded_and_never_supplies_a_cached_frame(self):
        self.owner.last_play_state={'session':'old'}
        for value in (None,PermissionError(),json.JSONDecodeError('partial','',0)):
            read=Mock(side_effect=value,return_value=None)
            with patch.object(daemon.time,'sleep') as wait:
                self.assertIsNone(self.owner.read_heartbeat(read))
            self.assertEqual(read.call_count,4)
            self.assertAlmostEqual(sum(c.args[0] for c in wait.call_args_list),.048)

    def test_complete_heartbeat_has_no_retry_cost(self):
        state={'session':'active','schema':3}
        with patch.object(daemon.time,'sleep',side_effect=AssertionError):
            self.assertIs(self.owner.read_heartbeat(lambda:state),state)
            with self.assertRaises(ValueError):
                self.owner.read_heartbeat(Mock(side_effect=ValueError('status predates this client')))

    def test_transient_window_gap_cannot_switch_to_another_client(self):
        for replacement in (None,(124,2),(123,2),(123,1)):
            d=self.owner
            d.play_hwnd=123
            d.play_pid=1
            state=dict(session='active',in_battle=True,battle_seq=1,guard=False)
            d.state=Mock(return_value=state)
            d.session='active'
            d.run_seen=d.halt_seen=0
            d.start_task(dict(count=1),'test')
            d.outside_intervention=Mock(return_value=None)
            d.rebind=Mock(return_value=False)
            with patch.object(daemon,'game_window',side_effect=[None,replacement]),patch.object(daemon.time,'sleep'):
                _,window=d.step()
            if replacement==(123,1):
                self.assertEqual(window,replacement)
                self.assertIsNotNone(d.task)
            else:
                self.assertIsNone(window)
                self.assertIsNone(d.task)
                d.rebind.assert_not_called()

    def test_missing_heartbeat_is_not_reported_as_game_exit(self):
        d=self.owner
        d.state=Mock(return_value=None)
        d.rebind=Mock()
        with patch.object(daemon,'game_window',return_value=(123,1)):
            d.step()
        self.assertIsNone(d.task)
        self.assertIn('心跳',d.result)
        d.rebind.assert_not_called()
