"""Exercise the reported queue timing with fake devices; no game window."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from tools import auto_task_daemon as host
from tests.test_windows_input import Clock, FakeBackend
from wows_autopilot.duty_handoff import DutyHandoff, ENV
from wows_autopilot.operator_control import OperatorControl
from wows_autopilot.operator_presence import OperatorInput, TaskStopKeys
from wows_autopilot.task_focus import DutyMenuInput


class HandoffTests(TestCase):
    def setUp(self):
        self.time=Clock()
        self.time.now=100.
        self.channel=DutyHandoff.create()
        self.addCleanup(self.channel.close)
        self.state=dict(session='auto',battle_seq=1,in_battle=False)
        self.keys=set()
        self.user=Mock()
        self.user.GetForegroundWindow.return_value=70
        self.user.GetAsyncKeyState.side_effect=lambda vk:0x8000 if vk in self.keys else 0
        for stub in (patch.dict(os.environ,{ENV:self.channel.name,'WOWS_AUTO_TASK':'1'}),
                     patch.object(host,'read_json',return_value=self.state),
                     patch.object(host,'user',self.user),
                     patch.object(host,'record'),patch.object(host.PortFlow,'installed',return_value=None),
                     patch('time.monotonic',lambda:self.time.now)):
            stub.start()
            self.addCleanup(stub.stop)
        d=self.daemon=host.Daemon.__new__(host.Daemon)
        d.join=('auto',1,self.channel)
        d.child_kind='next_battle'
        d.session='auto'
        d.play_hwnd=70
        d.task={'completed':1,'count':10,'exit_when_done':True}
        d.task_started_at=d.outside_since=98.
        d.operator=OperatorInput(lambda:self.time.now)
        d.continuation=d.dead_exit=d.exit_origin=d.pending_start=None
        d.stop_keys=TaskStopKeys()
        d.request_stop=Mock()
        d.note=Mock()
        d.failures=0
        self.backend=FakeBackend()
        self.backend.menu_cursor_matches=lambda p:True
        self.io=DutyMenuInput(self.backend,Mock(),clock=lambda:self.time.now,sleep=self.time.sleep)
        self.addCleanup(self.io.handoff.close)

    def press(self,*keys):
        d=self.daemon
        self.keys=set(keys)
        d.stop_keys.poll(self.user,True,d.outside_play,battle_edge=self.channel.toggle)
        d.consume_stop_key()

    def test_automatic_restore_does_not_race_guard_or_mask_takeover(self):
        d=self.daemon
        d.task['guard']=True
        self.channel.mark_submitted()
        self.io.handoff.set_reactivating(True)
        with patch.object(host,'bound_game_window',return_value=True), \
             patch.object(host,'bring_to_front',return_value=False) as restore:
            d.maintain_foreground((70,1))
            self.time.now+=.40
            d.maintain_foreground((70,1))
            restore.assert_not_called()
            self.channel.toggle()
            self.assertEqual(self.io.handoff.edges,1)
            self.channel.toggle()
            self.time.now+=1.
            d.maintain_foreground((70,1))
            restore.assert_called_once_with(70,1)
            self.io.handoff.set_reactivating(False)
            d.maintain_foreground((70,1))
            self.assertEqual(restore.call_count,2)

    def test_loading_takeover_releases_focus_immediately_and_does_not_rearm_queue(self):
        d=self.daemon
        d.task['guard']=True
        self.channel.mark_submitted()
        with patch.object(host,'bound_game_window',return_value=True), \
             patch.object(host,'bring_to_front',return_value=False) as restore:
            self.press(45)
            self.assertTrue(d.task['stop_after_battle'])
            d.maintain_foreground((70,1))
            self.time.now+=20
            d.maintain_foreground((70,1))
            restore.assert_not_called()
            op=OperatorControl(70,user=self.user,show_badge=False)
            self.addCleanup(op._handoff.close)
            self.assertTrue(op.manual)
            self.press()
            self.press(45)
            op.poll_hotkey()
            self.assertFalse(op.manual)
            d.maintain_foreground((70,1))
            restore.assert_called_once_with(70,1)
            op.toggle('badge_click')
            d.maintain_foreground((70,1))
            self.assertEqual(restore.call_count,1)
            self.assertTrue(d.task['stop_after_battle'])
            restarted=OperatorControl(70,user=self.user,show_badge=False)
            self.addCleanup(restarted._handoff.close)
            self.assertTrue(restarted.manual)
            self.assertTrue(self.io.handoff.requested_manual)

    def test_login_second_queue_left_click_before_hud(self):
        d=self.daemon
        self.io.click((400,20))
        self.assertIsNone(self.channel.submitted)
        self.io.click((800,30),reserve_press=lambda:lambda:None)
        self.assertIsNotNone(self.channel.submitted)
        self.time.now=self.channel.submitted+25.916
        d.operator.record('left_click',(400,30))
        self.assertIsNone(d.outside_intervention(self.state))
        self.assertFalse(d.outside_play())
        self.state.update(battle_seq=2,in_battle=True)
        self.assertIsNone(d.outside_intervention(self.state))
        self.state['in_battle']=False
        self.assertIsNone(d.outside_intervention(self.state))
        self.time.now+=2
        d.operator.record('left_click')
        self.assertEqual(d.outside_intervention(self.state)['input'],'left_click')
        self.assertTrue(d.outside_play())

    def test_unposted_or_wrong_owner_never_hides_mouse_down(self):
        d=self.daemon
        with self.assertRaises(ValueError):
            self.io.post_continuation((67,20),Mock(side_effect=ValueError('changed')),Mock())
        self.assertIsNone(self.channel.submitted)
        d.operator.record('left_click')
        self.assertTrue(d.outside_intervention(self.state))
        self.time.now+=.1
        self.channel.mark_submitted()
        self.assertTrue(d.outside_intervention(self.state))  # click was before submission
        self.time.now+=1.
        d.operator.record('right_click')
        for change in ({'battle_seq':2},{'session':'other'}):
            self.assertTrue(d.outside_intervention(dict(self.state,**change)))
        d.child_kind='final_port'
        self.assertTrue(d.outside_intervention(self.state))

    def test_direct_reentry_wait_uses_the_same_input_boundary(self):
        d=self.daemon
        d.child_kind='results_exit'
        self.io.post_continuation((123,45),lambda:None,lambda:None)
        self.time.now+=2
        d.operator.record('right_click')
        self.assertIsNone(d.outside_intervention(self.state))
        d.child_kind=None
        d.continuation=Mock()
        self.assertIsNone(d.outside_intervention(self.state))
        d.continuation=None
        self.assertIsNotNone(d.outside_intervention(self.state))

    def test_held_custom_key_over_loading_and_restart_of_current_battle_only(self):
        d=self.daemon
        self.channel.mark_submitted()
        d.stop_keys.binding.vk=0x24  # Home
        self.press(0x24)
        self.assertTrue(d.task['stop_after_battle'])
        self.assertFalse(d.task['exit_when_done'])
        self.state.update(battle_seq=2,in_battle=True)
        runner=OperatorControl(70,user=self.user,show_badge=False,toggle_vk=0x24)
        self.addCleanup(runner.close)
        self.assertTrue(runner.manual)
        self.press(0x24)
        self.assertFalse(runner.poll_hotkey())
        self.press()
        self.press(0x24)
        self.assertTrue(runner.poll_hotkey())
        self.assertFalse(runner.manual)
        self.assertTrue(d.task['stop_after_battle'])
        self.assertEqual(len(runner.history),2)
        self.press(0x7b)
        self.assertIsNone(d.task)

    def test_foreground_loss_cannot_toggle_on_a_key_in_another_window(self):
        self.channel.mark_submitted()
        self.user.GetForegroundWindow.return_value=71
        self.press(0x2d)
        self.assertEqual(self.channel.edges,0)
        self.assertNotIn('stop_after_battle',self.daemon.task)

    def test_cross_process_boundary_and_fresh_attempt_do_not_share_events(self):
        # Exercise the real transport, never the keyboard or a game client.
        code=('from wows_autopilot.duty_handoff import DutyHandoff; '
              'h=DutyHandoff.attached();assert h and h.submitted is None;'
              'h.mark_submitted();h.close()')
        subprocess.run([sys.executable,'-B','-c',code],check=True,
                       cwd=Path(__file__).resolve().parents[1])
        self.assertIsNotNone(self.channel.submitted)
        self.channel.toggle()
        fresh=DutyHandoff.create()
        self.addCleanup(fresh.close)
        self.assertIsNone(fresh.submitted)
        self.assertEqual(fresh.edges,0)

    def test_real_launch_card_and_menu_share_only_this_sessions_ticket(self):
        with TemporaryDirectory() as tmp,patch.object(host,'WORK',Path(tmp)), \
             patch.object(host,'STOP',Path(tmp)/'stop.json'),patch.object(host,'STATUS',Path(tmp)/'status.json'), \
             patch.object(host,'CARD',Path(tmp)/'card.json'),patch.object(host.threading,'Thread'), \
             patch.object(host,'OperatorInput'),patch.object(host.subprocess,'Popen')as spawn:
            d=host.Daemon()
            d.note=Mock()
            d.session='auto'
            d.run_seen,d.halt_seen=55,0
            d.start_task(dict(count=2,guard=False),'window')
            state=d.last_play_state=dict(self.state,control_mode='internal')
            spawn.return_value.pid=234
            d.launch('next_battle')
            env=spawn.call_args.kwargs['env']
            d.publish(state,(70,12))
            card=json.loads(host.CARD.read_text())
            self.assertEqual(json.loads(env['WOWS_DUTY_STEP']),card['dock_start']['step'])
            self.assertEqual(env['WOWS_DOCK_TICKET'],card['dock_start']['ticket'])
            with patch.dict(os.environ,env):
                child=DutyHandoff.attached()
                child.mark_submitted()
                child.close()
            self.assertIsNotNone(d.queued_at(state))
            self.assertIsNone(d.queued_at(dict(state,battle_seq=2)))
            d.publish(dict(state,battle_seq=2,in_battle=True),(70,12))
            self.assertNotIn('dock_start',json.loads(host.CARD.read_text()))
            d.join[2].close()
