import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from wows_autopilot.continuation import Continuation, request_record


def sample(at, seq, serial, phase):
    return dict(at=at,seq=seq,session=90,schema=1,in_battle=True,read_only=True,
                battle_serial=serial,transitions=[dict(kind='shown',serial=serial,at=at-.2)],
                changes=[dict(at=at,seq=seq,fields=dict(battle=True,ended=phase=='battle_ended',
                        own=dict(alive=phase=='alive',respawn=0)))])


class ContinuationTests(unittest.TestCase):
    @unittest.skipUnless(os.name=='nt','Windows service')
    def test_repeated_zero_decision_failures_do_not_count_or_start_another_match(self):
        from tools import auto_task_daemon as daemon
        with (TemporaryDirectory() as folder,patch.object(daemon,'STOP',Path(folder)/'stop'),
              patch.object(daemon.threading,'Thread'),patch.object(daemon,'OperatorInput')):
            d=daemon.Daemon()
            d.note=Mock()
            d.start_task(dict(count=3),'window')
            original=d.task
            d.child_kind='next_battle'
            d.child=Mock(pid=500)
            d.child.poll.return_value=0
            d.child_log=Path(folder)/'idle.log'
            d.child_log.write_text('{"completion":"battle_inactive_outcome_unverified",'
                                   '"accepted_decisions":0,"recovered_errors":155}',encoding='utf8')
            d.reap(dict(session='s',battle_seq=1,in_battle=False))
            self.assertIsNone(d.task)
            self.assertEqual(original['completed'],0)
            self.assertIn('未接管',d.result)

    def setUp(self):
        self.key=('task-A',4)
        self.state=dict(session='task-A',battle_seq=5,in_battle=True,at=105.)
        self.flow=Mock(build='13699633')
        self.after=sample(105.,60,5,'alive')
        self.flow.read.return_value=(self.after,{})

    def receipt(self,phase='sunk'):
        return Continuation.from_log(request_record(sample(100.,50,4,phase),100.1),self.key,610)

    def poll(self, receipt, **update):
        return receipt.poll(dict(self.state,**update),self.flow,now=105.1,monotonic=15)

    def test_shown_requires_new_serial_and_matching_session_and_event(self):
        for phase in ('sunk','battle_ended'):
            wait=self.receipt(phase)
            self.assertEqual(self.poll(wait),'shown_by_both')
            for fields in (dict(in_battle=False),dict(battle_seq=4),dict(at=98),dict(at=106)):
                self.assertEqual(self.poll(wait,**fields),'waiting')
            self.assertEqual(self.poll(wait,session='other'),'session_changed')
            self.assertEqual(self.poll(wait,battle_seq=6),'serial_changed')
        self.after['transitions']=[dict(kind='quit',serial=4,at=104.9)]
        self.assertEqual(self.poll(self.receipt()),'waiting')
        self.after['transitions']=[dict(kind='shown',serial=5,at=99)]
        self.assertEqual(self.poll(self.receipt()),'waiting')

    def test_unconfirmed_cannot_be_inferred_from_text(self):
        self.assertIsNone(Continuation.from_log('{"next_battle": true}',self.key,610))
        self.assertIsNone(Continuation.from_log('port-continuation {',self.key,610))
        wait=Continuation.from_log(request_record(None,100),self.key,610)
        self.assertEqual(self.poll(wait,in_battle=False),'waiting')
        self.assertEqual(self.poll(wait),'shown_by_task')
        self.assertEqual(wait.poll(dict(self.state,in_battle=False),None,now=715,monotonic=610),'unconfirmed')

    @unittest.skipUnless(os.name=='nt','Windows service')
    def test_status_busy_coalesces_newest_state_without_stopping_owner(self):
        from tools import auto_task_daemon as daemon
        with (patch.object(daemon.threading,'Thread'), patch.object(daemon,'OperatorInput'),
              patch.object(daemon,'write_json') as write,patch.object(daemon.time,'monotonic',return_value=55)):
            d=daemon.Daemon()
            d.note=Mock()
            d.child=Mock(pid=233)
            d.child_kind='next_battle'
            d.task=dict(completed=0,count=2,guard=True)
            # Seed the actual composite card identity. The three failures
            # below exercise STATUS replacement, not a CARD write.
            d.publish(dict(in_battle=True,seq=16),(22,42))
            self.assertEqual(write.call_args.args[0],daemon.STATUS)
            write.reset_mock()
            d.last_status=None
            write.side_effect=[PermissionError(5,'busy'), PermissionError(5,'busy'),None]
            for n in (17,18):
                d.publish(dict(in_battle=True,seq=n),(22,42))
                self.assertIsNone(d.last_status)
                self.assertIsNone(d.stop_sent)
            d.note.assert_called_once()
            d.publish(dict(in_battle=True,seq=19),(22,42))
            self.assertEqual(d.last_status['mod_state']['seq'],19)
            self.assertEqual(d.last_status['run_pid'],233)
            self.assertEqual(write.call_count,3)

    @unittest.skipUnless(os.name=='nt','Windows service')
    def test_queue_status_is_display_only_and_skipped_during_active_play(self):
        from tools import auto_task_daemon as daemon
        d=daemon.Daemon.__new__(daemon.Daemon)
        d.task=dict(count=2,completed=0,guard=False)
        d.child_kind='next_battle'
        d.continuation=None
        with patch.object(daemon.PortFlow,'queue_label',return_value='正在匹配') as label:
            self.assertIn('战斗中',d.card_status(dict(in_battle=True)))
            label.assert_not_called()
            self.assertIn('正在匹配',d.card_status(dict(in_battle=False)))
            d.continuation=object()
            self.assertIn('已请求继续，正在匹配',d.card_status(dict(in_battle=False)))
            label.return_value=None
            self.assertIn('等待新对局确认',d.card_status(dict(in_battle=False)))
            self.assertIsNotNone(d.continuation)
            self.assertEqual(d.task['completed'],0)

    @unittest.skipUnless(os.name=='nt','Windows service')
    def test_late_helper_failure_does_not_requeue_or_rebind_until_new_battle(self):
        from tools import auto_task_daemon as daemon
        with (TemporaryDirectory() as folder, patch.object(daemon,'game_window',return_value=(22,42)),
                patch.object(daemon,'WORK',Path(folder)),patch.object(daemon,'STOP',Path(folder)/'stop'),
                patch.object(daemon,'record'), patch.object(daemon.time,'time',return_value=105.1),
                patch.object(daemon.time,'monotonic',return_value=15),
                patch.object(daemon.threading,'Thread'),patch.object(daemon,'OperatorInput'),
                patch.object(daemon.PortFlow,'installed',return_value=self.flow)):
            d=daemon.Daemon()
            d.note=Mock()
            d.launch=Mock()
            d.rebind=Mock(return_value=True)
            d.session='task-A'
            d.halt_seen=d.run_seen=0
            d.start_task(dict(count=2),'window')
            d.battle_key=d.exit_origin=d.dead_exit=self.key
            d.state=Mock(return_value=dict(self.state,guard=False,battle_seq=4))
            d.outside_intervention=Mock(return_value=None)
            d.child_kind='dead_exit'
            d.child=Mock(pid=233)
            d.child.poll.return_value=1
            d.child_log=Path(folder)/'trial-exit.log'
            d.child_log.write_text(request_record(sample(100.,50,4,'sunk'),100.1),encoding='utf8')
            d.step()
            self.assertIsNotNone(d.continuation)
            d.state.return_value.update(in_battle=False)
            d.step()
            d.launch.assert_not_called()
            d.rebind.assert_not_called()
            d.state.return_value.update(in_battle=True,battle_seq=5)
            d.step()
            d.launch.assert_called_once_with('take_over')
            self.assertIsNone(d.continuation)
            d.note.assert_any_call('continue_receipt',result='shown_by_both',battle_seq=5)
