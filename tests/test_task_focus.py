"""No live input: all focus edges use in-memory controls and mock clocks."""
from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from tools import auto_task_daemon as daemon
from tools.leave_dead_battle import finish_in_port
from tools.queue_asymmetric_port import process_port
from wows_autopilot.port_flow import PortFlow
from wows_autopilot.port_observation import inspect_continuation
from wows_autopilot.task_focus import MenuFocus, DutyMenuInput, resume_menu
from wows_autopilot.windows_input import ForegroundUnavailable, OperatorTakeover
from tests.test_windows_input import Clock, FakeBackend


class GuardedMenuTests(TestCase):
    def setUp(self):
        env=patch.dict(os.environ, WOWS_AUTO_TASK='1', WOWS_FOCUS_SESSION='test',
                       WOWS_FOCUS_HALT='0', WOWS_FOCUS_RUN='3')
        env.start()
        self.addCleanup(env.stop)
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.source=self.root/'mock/13699633/res_mods/PnFMods/TelemetryProbe'
        self.clock=Clock()
        self.clock.now=100.
        self.now=lambda: self.clock.now
        self.focus=MenuFocus(self.root,self.source,clock=self.now,wall=self.now,pause=self.clock.sleep)
        self.focus.state.parent.mkdir(parents=True)
        self.state=dict(at=100.,session='test',run_token=3,halt_token=0,guard=True,schema=3)
        self.write()
        self.backend=FakeBackend()
        self.backend.menu_cursor_matches=lambda pos:True
        self.backend.assert_target=self.check
        self.io=DutyMenuInput(self.backend,self.focus,clock=self.now,sleep=self.clock.sleep)

    def write(self):
        self.focus.state.write_text(json.dumps(self.state),encoding='utf8')

    def check(self):
        if not self.backend.focused:raise ForegroundUnavailable('focus lost')

    def test_focus_wait_is_not_authority_to_revive_a_task(self):
        for changes in (dict(session='other'),dict(guard=False),dict(halt_token=1),
                        dict(run_token=4),dict(at=0)):
            with self.subTest(changes=changes):
                original=dict(self.state)
                self.state.update(changes)
                self.write()
                with self.assertRaisesRegex(RuntimeError,'ownership'):
                    self.focus.wait(self.check,ForegroundUnavailable())
                self.state=original
        self.write()
        with self.assertRaises(OperatorTakeover):
            self.focus.wait(self.check,OperatorTakeover())
        self.focus.stop.parent.mkdir(exist_ok=True)
        self.focus.stop.write_text('{}')
        with self.assertRaisesRegex(RuntimeError,'stop requested'):
            self.focus.wait(self.check,ForegroundUnavailable())
        self.assertEqual(self.backend.events,[])

    def test_permanent_focus_loss_respects_absolute_deadline(self):
        self.backend.focused=False
        with self.assertRaisesRegex(RuntimeError,'timed out'):
            resume_menu(self.io,ForegroundUnavailable(),remaining=.2)
        self.assertLess(self.now(),100.27)
        self.assertEqual(self.backend.events,[])

    def test_new_window_origin_during_hover_rebuilds_queue_from_new_readings(self):
        # The initial click must stop before any key or button down. The next
        # verified dock action is allowed, using its own receipt and point.
        point=[(0,0)]
        self.backend.menu_origin=lambda:point[0]
        moves=[]
        def observe():
            moves.append(point[0])
            return 'queue', ((960,30) if point[0]==(0,0) else (958,29))
        def drag_once():
            if point[0]==(0,0) and self.backend.events:
                point[0]=(300,80)
        self.clock.callback=drag_once
        receipt=self.root/'attempt.json'
        with patch('tools.queue_asymmetric_port.time.monotonic',self.now), \
             patch('tools.queue_asymmetric_port.time.sleep',self.clock.sleep):
            process_port('case7',receipt,self.io,self.backend,self.check,observe)
        self.assertEqual(moves,[(0,0),(0,0),(300,80),(300,80)])
        self.assertEqual(json.loads(receipt.read_bytes())['point'],[958,29])
        self.assertEqual(self.backend.events,[('move_absolute',960,30),('move_absolute',958,29),
                                              ('mouse_down','left'),('mouse_up','left')])

    def test_focus_lost_after_down_releases_once_and_retains_queue_receipt(self):
        sent=[]
        def lost_after_press():
            if self.io.presses and not sent:
                sent.append(self.now());self.backend.focused=False
            if sent and self.now()-sent[0]>.12:self.backend.focused=True
        self.clock.callback=lost_after_press
        receipt=self.root/'attempt.json'
        with patch('tools.queue_asymmetric_port.time.monotonic',self.now), \
             patch('tools.queue_asymmetric_port.time.sleep',self.clock.sleep):
            process_port('case7',receipt,self.io,self.backend,self.check,lambda:('queue',(960,30)))
        self.assertTrue(self.backend.focused)
        self.assertEqual(json.loads(receipt.read_bytes())['state'],'reserved')
        self.assertEqual(self.backend.events,[('move_absolute',960,30),('mouse_down','left'),('mouse_up','left')])
        self.assertEqual(self.io.held,[])

    def test_ambiguous_transport_never_repeats_a_queue_click(self):
        original=self.backend.send
        def send(event,*args):
            original(event,*args)
            if event=='mouse_down':raise ForegroundUnavailable('during insertion')
        self.backend.send=send
        receipt=self.root/'attempt.json'
        with patch('tools.queue_asymmetric_port.time.monotonic',self.now), \
             patch('tools.queue_asymmetric_port.time.sleep',self.clock.sleep):
            with self.assertRaisesRegex(RuntimeError,'transport outcome unknown'):
                process_port('case7',receipt,self.io,self.backend,self.check,lambda:('queue',(960,30)))
        self.assertTrue(receipt.is_file())
        self.assertEqual(self.backend.events.count(('mouse_down','left')),1)

    def run_dock(self,observe):
        receipt=self.root/'port-queue-attempt.json'
        with patch('tools.queue_asymmetric_port.time.monotonic',self.now), \
             patch('tools.queue_asymmetric_port.time.sleep',self.clock.sleep):
            process_port('case7',receipt,self.io,self.backend,self.io.check,observe)
        return receipt

    def test_displaced_cursor_discards_both_reads_but_not_the_capture(self):
        # Tierra, 08:11:24 and 08:11:42 missed the pointer before down.
        def moved():return sum(e[0]=='move_absolute' for e in self.backend.events)
        self.backend.menu_cursor_matches=lambda point:moved()>2
        observe=Mock(side_effect=lambda:('queue',(960+moved(),30)))
        receipt=self.run_dock(observe)
        self.assertEqual(observe.call_count,6)
        self.assertEqual(self.backend.events,[('move_absolute',960,30),('move_absolute',961,30),
                            ('move_absolute',962,30),('mouse_down','left'),('mouse_up','left')])
        self.assertEqual(json.loads(receipt.read_bytes())['point'],[962,30])

    def test_miss_after_reservation_requires_its_exact_revocation(self):
        receipt=self.root/'port-queue-attempt.json'
        misses=[]
        def matches(point):
            if receipt.exists() and not misses:
                misses.append(receipt.read_bytes())
                return False
            return True
        self.backend.menu_cursor_matches=matches
        self.run_dock(lambda:('queue',(960+len(misses),30)))
        self.assertEqual(json.loads(receipt.read_bytes())['point'],[961,30])
        self.assertEqual(self.backend.events.count(('mouse_down','left')),1)

    def test_changed_receipt_or_stop_never_retries_a_pointer_miss(self):
        receipt=self.root/'port-queue-attempt.json'
        def replaced(point):
            if not receipt.exists():return True
            receipt.write_text('other')
            return False
        self.backend.menu_cursor_matches=replaced
        with self.assertRaisesRegex(RuntimeError,'reservation changed'):
            self.run_dock(lambda:('queue',(960,30)))
        self.assertEqual(receipt.read_text(),'other')
        self.assertEqual(self.backend.events,[('move_absolute',960,30)])

    def test_cursor_wait_bounded_and_uncertain_down_blocked(self):
        self.backend.menu_cursor_matches=lambda point:False
        with self.assertRaisesRegex(RuntimeError,'no press issued'):
            self.run_dock(lambda:('queue',(960,30)))
        self.assertEqual(self.backend.events,[('move_absolute',960,30)]*3)
        self.assertFalse((self.root/'port-queue-attempt.json').exists())

    def test_stop_token_changed_during_miss(self):
        self.backend.menu_cursor_matches=lambda point:False
        self.state['halt_token']=1
        self.write()
        with self.assertRaisesRegex(RuntimeError,'ownership'):
            self.run_dock(lambda:('queue',(960,30)))
        self.assertEqual(self.backend.events,[('move_absolute',960,30)])

    def test_resize_during_hover_rebinds_metrics_and_remeasures_before_down(self):
        from wows_autopilot.windows_input import WindowBinding,ViewportChanged
        b=self.backend
        b.watch_viewport=True
        b.binding=WindowBinding(21,45,'bound',1920,1080,96,'physical_client_pixels')
        current=WindowBinding(21,45,'bound',2400,1350,120,'physical_client_pixels')
        def verify():
            if b.events and b.binding!=current:raise ViewportChanged(current)
        b.assert_target=verify
        observe=Mock(side_effect=lambda:('queue',(b.binding.width//2,30)))
        self.run_dock(observe)
        self.assertEqual(b.binding,current)
        self.assertEqual(observe.call_count,4)
        self.assertEqual(b.events,[('move_absolute',960,30),('move_absolute',1200,30),
                                   ('mouse_down','left'),('mouse_up','left')])

    def test_no_continuation_receipt_for_pre_press_focus_loss(self):
        reserve=Mock()
        def decline():
            self.backend.focused=False
        with self.assertRaises(ForegroundUnavailable):
            self.io.post_continuation((1582,1000),decline,reserve)
        reserve.assert_not_called()
        self.backend.focused=True
        self.io.post_continuation((1582,1000),lambda:None,reserve)
        reserve.assert_called_once()
        self.assertEqual(self.backend.events.count(('mouse_down','left')),1)

    def test_pre_press_rollback_preserves_prior_native_selection_and_high_water_mark(self):
        f=PortFlow(self.source)
        f.prepared={'native_ship'}
        before=f.unposted_intent()
        f.prepared.add('native_mode')
        f.returned=True
        f.last_seq=17100
        f.previous=f.accepted=('old',1)
        f.discard_screen(before)
        self.assertFalse(f.returned)
        self.assertEqual(f.prepared,{'native_ship'})
        self.assertIsNone(f.accepted)
        self.assertIsNone(f.previous)
        self.assertEqual(f.last_seq,17100)

    def test_sunk_focus_loss_after_escape_rechecks_the_same_match(self):
        # Replay the failure at 16:32:05: Escape succeeded, the very next
        # modal observation lost foreground. Do not press Escape a second time.
        data=json.loads((Path(__file__).parent/'fixtures/port-results-13699633.json').read_bytes())
        row=next(c for c in data['changes'] if c['seq']==323)
        live=dict(data,seq=323,at=row['at'],changes=[row],in_battle=True)
        self.clock.now=live['at']
        self.state['at']=self.now()
        self.write()
        fields=row['fields']
        fields.update(battle=True,ended=False,own=dict(alive=False,respawn=0))
        win=fields['windowManager']['rows'][0]['windows']
        win['top']='Battle'
        flow=Mock(build='13699633')
        flow.observe.return_value='port_verified',None
        def tick(delay):
            self.clock.now+=delay
            live.update(seq=live['seq']+1,at=self.now())
            if ('mouse_up','left') in self.backend.events:live['in_battle']=False
            if not self.backend.focused:self.backend.focused=True
            elif ('key_up','escape') in self.backend.events and win['top']=='Battle':
                win['top']='ConfirmExitBattleModalWindow'
                self.backend.focused=False
        self.focus.pause=tick
        def terminal():
            return deepcopy(live),inspect_continuation(live,session=live['session'],now=self.now(),build=flow.build)
        def measured(snapshot):
            self.assertEqual(snapshot['changes'][-1]['fields']['windowManager']['rows'][0]['windows']['top'],
                             'ConfirmExitBattleModalWindow')
            return (807,543)
        with patch('tools.queue_asymmetric_port.time.sleep',side_effect=tick), \
             patch('tools.queue_asymmetric_port.time.monotonic',side_effect=self.now):
            receipt=finish_in_port(1,flow,self.io,self.backend,self.io.check,terminal,Mock(),Mock(),
                measure_exit=measured,clock=self.now,pause=tick,timeout=10)
        self.assertTrue(receipt['verified_port'])
        self.assertEqual(receipt['queue_clicks'],0)
        self.assertEqual(self.backend.events,[('key_down','escape'),('key_up','escape'),
            ('move_absolute',807,543),('mouse_down','left'),('mouse_up','left')])


class ResidentFocusTests(TestCase):
    def setUp(self):
        with patch.object(daemon.threading,'Thread'),patch.object(daemon,'OperatorInput'):
            self.d=daemon.Daemon()
        d=self.d
        d.session='test'
        d.halt_seen=0
        d.run_seen=3
        d.note=Mock()
        d.play_hwnd=35
        d.play_pid=42
        d.start_task(dict(count=1,guard=True),'window')
        self.window=(35,42)
        self.state=dict(session='test',halt_token=0,run_token=3,guard=True,at=500.)
        d.outside_intervention=Mock(return_value=None)
        self.api=Mock()
        self.api.GetForegroundWindow.return_value=8
        self.api.IsIconic.return_value=False
        self.api.GetAsyncKeyState.return_value=0
        self.api.GetGUIThreadInfo.return_value=0
        for patcher in (patch.object(daemon,'user',self.api),patch.object(daemon,'bound_game_window',return_value=True)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_focus_guard_remains_active_through_all_child_transitions(self):
        d=self.d
        def restore(hwnd,pid):
            self.assertEqual((hwnd,pid),self.window)
            self.api.GetForegroundWindow.return_value=hwnd
            return True
        with patch.object(daemon,'bring_to_front',side_effect=restore):
            for kind in ('next_battle',None,'take_over','dead_exit','results_exit',None,'final_port'):
                self.api.GetForegroundWindow.return_value=8
                d.child_kind=kind
                d.continuation=object()if not kind else None
                d.maintain_foreground(self.window)
            self.assertEqual((d.focus_attempts,d.focus_restores),(7,7))

    def test_guard_checks_foreground_before_next_daemon_tick_without_launching_anything(self):
        d=self.d
        clock=Clock()
        d.stop_keys.signal.wait=Mock(side_effect=clock.sleep)
        def restore(*args):
            self.api.GetForegroundWindow.return_value=35
            self.assertLessEqual(clock.now,.11)
            return True
        with patch.object(daemon,'read_json',return_value=self.state), \
            patch.object(daemon,'bring_to_front',side_effect=restore) as wake, \
            patch.object(daemon.time,'time',return_value=500.), \
            patch.object(daemon.time,'monotonic',side_effect=lambda:clock.now):
            d.wait_for_next_step()
            wake.assert_called_once_with(*self.window)
        self.assertEqual(d.focus_restores,1)
        self.assertIsNone(d.child)

    def test_stopping_changed_session_stale_client_and_manual_takeover_are_honored(self):
        d=self.d
        with patch.object(daemon,'bring_to_front') as wake:
            d.task['guard']=False
            d.maintain_foreground(self.window)
            d.task['guard']=True
            d.stop_keys.signal.set()
            d.maintain_foreground(self.window)
            d.stop_keys.signal.clear()
            with patch.object(daemon,'bound_game_window',return_value=False):
                d.maintain_foreground(self.window)
            for change in (dict(session='new'),dict(halt_token=1),dict(guard=False),dict(at=400.)):
                with patch.object(daemon,'read_json',return_value=dict(self.state,**change)), \
                     patch.object(daemon.time,'time',return_value=500.), \
                     patch.object(d.stop_keys.signal,'wait',return_value=False):
                    d.wait_for_next_step()
            d.child_kind='next_battle'
            d.task['stop_after_battle']=True
            with patch.object(daemon,'read_json',return_value={'operator_control':{'manual':True}}):
                d.maintain_foreground(self.window)
            d.task=None
            d.maintain_foreground(self.window)
            wake.assert_not_called()

    def test_game_frame_drag_does_not_count_as_a_port_click(self):
        def translate(hwnd,ptr):
            pt=ptr._obj
            pt.x-=100
            pt.y-=80
            return 1
        def rect(hwnd,ptr):
            ptr._obj.right=1920
            ptr._obj.bottom=1080
            return 1
        u=self.api
        u.WindowFromPoint.return_value=35
        u.GetAncestor.return_value=35
        u.ScreenToClient.side_effect=translate
        u.GetClientRect.side_effect=rect
        d=self.d
        self.assertFalse(d.client_click((400,69)))       # title bar
        self.assertTrue(d.client_click((130,95)))        # actual client action
        u.GetAncestor.return_value=85
        self.assertFalse(d.client_click((130,95)))       # different foreground
        d.task['guard']=False
        self.assertTrue(d.client_click((400,69)))        # legacy unguarded handoff

    def test_loading_rechecks_after_client_reload_focus_gap(self):
        from tools import prepare_asymmetric_battle as prepare
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            capture='asymmetric-battle-7'
            folder=root/'evidence/telemetry/trials'/capture
            folder.mkdir(parents=True)
            (root/'evidence/live-window.json').write_text('{}')
            staged=root/'stage.json'
            staged.write_text(json.dumps(dict(stage='capture_staged',capture_id=capture,deployed=True)))
            snap=dict(session='match',battle_serial=7,sequence=9,battle_started=True,
                      probe_sampling={'capture_limits':{'id':capture}})
            (root/'snapshot.json').write_text(json.dumps(snap))
            backend=Mock()
            def lose():
                (root/'snapshot.json').write_text(json.dumps(dict(snap,sequence=10)))
                raise ForegroundUnavailable('loading window changed focus')
            calls=[lose,lambda:backend]
            backend.after_client_reload.side_effect=lambda:calls.pop(0)()
            backend.assert_target=Mock()
            with patch.object(prepare,'ROOT',root),patch.object(prepare.host,'SOURCE',root), \
                 patch.object(prepare.host,'validate_installed_sources'),patch.object(prepare,'WindowBinding'), \
                 patch.object(prepare,'Win32Backend',return_value=backend),patch.object(prepare,'load_default_static_maps'), \
                 patch.object(prepare,'component_rows',return_value=[{}]), \
                 patch.object(prepare,'staged_hud',return_value=dict(ready=True,marker={})), \
                 patch.object(prepare,'bind_frame',return_value={}) as bind, \
                 patch.object(prepare,'save_binding',return_value={'bound':10}):
                self.assertEqual(prepare.await_binding(staged,2),{'bound':10})
                self.assertEqual(bind.call_args.args[1]['sequence'],10)
                self.assertEqual(bind.call_count,1)
