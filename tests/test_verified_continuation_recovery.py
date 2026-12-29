"""Do not send a second request when the reviewed replay transition is uncertain."""
from contextlib import ExitStack
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock,patch
from tools import auto_task_daemon as daemon
from tools import leave_dead_battle as terminal
from tests.test_windows_input import Clock, FakeBackend
from wows_autopilot.continuation import request_record,unposted_continuation
from wows_autopilot.port_flow import PortFlow,PortPreparationBlocked
from wows_autopilot.task_focus import DutyMenuInput


def negative(reason, **fields):
    result=dict(unposted=True,battle_serial=2,clicked=None,next_battle=False,state=reason)
    result.update(fields)
    return json.dumps(result)


class VerifiedReturnTests(TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        self.root=Path(stack.enter_context(TemporaryDirectory()))
        for target,name,value in ((daemon,'ROOT',self.root),(daemon,'WORK',self.root),
                (daemon,'STOP',self.root/'stop.json'),(daemon,'record',Mock()),(daemon,'startup',Mock()),
                (daemon,'OperatorInput',Mock()),(daemon.threading,'Thread',Mock()),
                (daemon.PortFlow,'installed',Mock()),(daemon,'game_window',Mock(return_value=None))):
            stack.enter_context(patch.object(target,name,value))
        self.d=daemon.Daemon()
        self.d.note=Mock()
        self.d.trace=Mock()
        self.d.session='s'
        self.d.halt_seen=0
        self.d.run_seen=7
        self.d.start_task(dict(count=5,guard=True,exit_when_done=True),'test')
        self.d.task['completed']=2
        self.d.battle_key=self.d.exit_origin=('s',2)
        self.state=dict(session='s',battle_seq=2,in_battle=True,guard=True,halt_token=0,run_token=7)

    def reap(self,kind,code,text):
        d=self.d
        d.child=Mock(pid=10)
        d.child.poll.return_value=code
        d.child_log=self.root/f'user-{kind}.log'
        d.child_log.write_text(text,encoding='utf-8')
        d.child_kind=kind
        d.reap(self.state)

    def test_sunk_cursor_lost_then_port_before_same_card(self):
        self.reap('dead_exit',2,negative('cursor_not_pressed'))
        d=self.d
        self.assertEqual(d.task['reentry_via_port'],'cursor_not_pressed')
        self.assertTrue(d.task['final_port'])
        self.assertIn('回港',d.card_status(self.state))
        with self.assertRaisesRegex(RuntimeError,'cannot queue'):d.launch('next_battle')
        self.assertIsNone(d.continuation)
        self.state['in_battle']=False
        self.reap('final_port',0,json.dumps(dict(verified_port=True,queue_clicks=0,battle_serial=2)))
        self.assertEqual(d.task['completed'],2)
        self.assertTrue(d.task['exit_when_done'])
        self.assertFalse(d.task.get('final_port'))
        self.assertFalse(d.task.get('reentry_via_port'))
        self.assertEqual(d.failures,0)
        self.assertIsNone(d.dead_exit)

    def test_unverified_exit_and_missing_button_need_explicit_negative_receipt(self):
        for reason in ('unverified','no_unique_button','view_changed','stale','geometry_changed','label_changed'):
            s=negative(reason)
            self.assertEqual(unposted_continuation(s,2,('s',2)),reason)
            for invalid in (s[:-1],negative(reason,unposted=False),negative(reason,clicked='yes'),
                    negative(reason,next_battle=True),negative(reason,cursor_verified_input_inserted=True),
                    negative(reason,battle_serial=3),'port-continuation {\n'+s):
                self.assertIsNone(unposted_continuation(invalid,2,('s',2)))
            self.assertIsNone(unposted_continuation(s,1,('s',2)))
        self.state['in_battle']=False
        self.reap('results_exit',2,negative('no_unique_button'))
        self.assertTrue(self.d.task['final_port'])
        self.reap('final_port',0,json.dumps(dict(verified_port=True,queue_clicks=0,battle_serial=3)))
        self.assertIsNone(self.d.task)

    def test_ambiguous_down_wins_even_over_later_negative_report(self):
        self.reap('dead_exit',2,request_record(None,100.)+'\n'+negative('unverified'))
        self.assertIsNotNone(self.d.continuation)
        self.assertFalse(self.d.task.get('final_port'))

    def test_no_return_authorization_after_stop(self):
        self.d.task['stop_after_battle']=True
        self.reap('dead_exit',2,negative('unverified'))
        self.assertIsNone(self.d.task)

    def test_client_changed_during_return(self):
        self.reap('dead_exit',2,negative('unverified'))
        self.state.update(in_battle=False,session='changed')
        self.reap('final_port',0,json.dumps(dict(verified_port=True,queue_clicks=0,battle_serial=2)))
        self.assertIsNone(self.d.task)

    def test_untouched_survey_or_partial_result_stays_with_the_previous_match(self):
        d=self.d
        self.state['in_battle']=False
        d.dead_exit=d.battle_key
        d.rebind=Mock(return_value=True)
        d.maintain_foreground=Mock()
        d.outside_intervention=Mock(return_value=None)
        d.launch=Mock()
        d.state=Mock(return_value=self.state)
        daemon.game_window.return_value=(22,78)
        daemon.PortFlow.installed.return_value.read.return_value=None
        d.step()
        d.launch.assert_not_called()
        self.assertEqual(d.task['reentry_via_port'],'post_battle_review')
        d.step()
        d.launch.assert_called_once_with('final_port')

    def test_logged_queue_attempt_survives_worker_loss_without_arming_another_match(self):
        capture='asymmetric-battle-20261228T081217579909Z'
        marker=self.root/'evidence/telemetry/trials'/capture/'port-queue-attempt.json'
        marker.parent.mkdir(parents=True)
        marker.write_text(json.dumps(dict(state='reserved',capture_id=capture)))
        self.state['in_battle']=False
        self.reap('next_battle',1,'Next asymmetric battle: '+capture+' next_battle_event')
        self.assertTrue(marker.exists())
        self.assertIsNone(self.d.task)
        self.assertIn('未重复排队',self.d.result)

    def test_real_menu_owner_reports_non_delivery_not_a_requeue(self):
        # A request was prepared in memory, but no native mouse-down could
        # be issued. Run the child entry and feed its real stdout to reap.
        client=self.root/'evidence/live-window.json'
        client.parent.mkdir(parents=True)
        client.write_text('{}')
        probe=self.root/'sandbox/TelemetryProbe/Main.py'
        probe.parent.mkdir(parents=True)
        probe.write_text('fixture')
        b=FakeBackend()
        b.menu_cursor_matches=lambda p:False
        b.binding=Mock()
        clock=Clock()
        io=DutyMenuInput(b,Mock(),clock=lambda:clock.now,sleep=clock.sleep)
        sender=Mock(build='13699633')
        observations=iter(range(50,60))
        def read(**kwargs):
            import time
            n=next(observations)
            return (dict(seq=n,at=time.time(),changes=[dict(seq=48)],session=100.,
                        battle_serial=2,in_battle=False),dict(phase='results'))
        sender.read.side_effect=read
        out=StringIO()
        with ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ,WOWS_AUTO_TASK='1',WOWS_EXIT_SERIAL='2'))
            stack.enter_context(patch('sys.argv',['leave_dead_battle.py','--results-only','2']))
            stack.enter_context(patch('wows_autopilot.windows_input.WindowBinding'))
            stack.enter_context(patch('wows_autopilot.windows_input.Win32Backend'))
            stack.enter_context(patch.object(terminal,'ROOT',self.root))
            stack.enter_context(patch.object(terminal,'menu_owner',return_value=(b,io)))
            stack.enter_context(patch.object(terminal,'check_live_rearm'))
            stack.enter_context(patch.object(terminal,'review_results',return_value=True))
            stack.enter_context(patch.object(terminal,'measure_solo_result',return_value=(1978,1250)))
            stack.enter_context(patch.object(terminal,'probe_directory',return_value=probe.parent))
            stack.enter_context(patch.object(terminal.PortFlow,'installed',return_value=sender))
            with redirect_stdout(out):code=terminal.main()
        self.assertEqual(code,2)
        self.assertEqual(b.events,[('move_absolute',1978,1250)])
        self.assertNotIn('port-continuation ',out.getvalue())
        self.state['in_battle']=False
        self.reap('results_exit',code,out.getvalue())
        self.assertEqual(self.d.task['reentry_via_port'],'cursor_not_pressed')

    def test_return_expiry_cannot_start_six_more_escape_workers(self):
        flow=PortFlow(self.root/'13699633/res_mods/PnFMods/TelemetryProbe',native=True)
        flow.pending=Mock()
        flow.pending.observe.return_value='expired'
        flow.read=Mock(return_value=({},dict(phase='results',reason='battleResultsStructured',top='ResultsScreen')))
        with self.assertRaisesRegex(PortPreparationBlocked,'port_return_unconfirmed'):
            flow.observe(self.fail,staged_return=True)
        self.assertIn('ResultsScreen',flow.last_report)
        self.reap('next_battle',1,json.dumps(dict(completion='port_preparation_blocked',
             reason='port_return_unconfirmed',observation=flow.last_report,queue_clicks=0)))
        self.assertIsNone(self.d.task)
        self.assertIn('回港',self.d.result)
        daemon.record.assert_called()

    def test_matching_heartbeat_waits_for_window_without_rebinding_or_queue(self):
        d=self.d
        d.play_hwnd=42;d.play_pid=110;d.client=(110,567)
        d.outside_intervention=Mock(return_value=None)
        d.rebind=Mock(return_value=False)
        d.launch=Mock();d.maintain_foreground=Mock()
        self.state.update(at=100.,schema=3)
        with patch.object(daemon,'game_window',side_effect=[None,None,None,(66,110)]), \
             patch.object(daemon,'process_start_ns',return_value=567),patch.object(daemon,'user') as user, \
             patch.object(daemon,'current_json',return_value=self.state),patch.object(daemon,'bound_game_window',return_value=True), \
             patch.object(daemon.time,'monotonic',return_value=101.),patch.object(daemon.time,'time',return_value=101.):
            user.IsWindow.return_value=False
            for _ in range(2):
                self.assertIsNone(d.step()[1])
                self.assertIsNotNone(d.task)
                self.assertIsNone(d.play_hwnd)
                d.rebind.assert_not_called()
                d.launch.assert_not_called()
                d.maintain_foreground.assert_not_called()
            self.assertEqual(d.step()[1],(66,110))
            self.assertIsNotNone(d.task)
            self.assertIsNone(d.window_review_until)
            d.launch.assert_not_called()

    def test_window_review_requires_same_heartbeat_and_has_a_deadline(self):
        d=self.d;d.launch=Mock();d.client=(110,567);d.maintain_foreground=Mock()
        d.outside_intervention=Mock(return_value=None)
        self.state.update(at=100.,schema=3)
        with patch.object(daemon,'process_start_ns',return_value=567),patch.object(daemon,'user') as user, \
             patch.object(daemon.time,'monotonic',return_value=101.),patch.object(daemon.time,'time',return_value=101.):
            user.IsWindow.return_value=False
            for changed in (dict(at=20.),dict(halt_token=1),dict(run_token=9),dict(session='other'),dict(guard=False)):
                d.start_task(dict(count=5,guard=True),'test')
                d.play_hwnd=42;d.play_pid=110
                with patch.object(daemon,'current_json',return_value=dict(self.state,**changed)):
                    d.step()
                self.assertIsNone(d.task)
            d.start_task(dict(count=5,guard=True),'test')
            d.window_review_until=100.
            d.step()
            self.assertIsNone(d.task)
            d.launch.assert_not_called()
            d.maintain_foreground.assert_not_called()
