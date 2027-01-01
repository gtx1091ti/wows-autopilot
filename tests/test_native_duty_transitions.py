"""The synthetic 13699633 dock and result states have no usable button pixels."""
from copy import deepcopy
import datetime
import json
import os
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from tests import test_external_tasks as external, test_native_port_login as login, test_port_flow as port
from tests import test_verified_continuation_recovery as recovery
from tests.test_windows_input import Clock, FakeBackend
from tools import auto_task_daemon as daemon
from tools.leave_dead_battle import finish_in_port
from tools.queue_asymmetric_port import process_port
from wows_autopilot.duty_handoff import DutyHandoff, ENV
from wows_autopilot.duty_plan import ASYM, COOP, MODE_IDS, MODE_TYPES, step_at
from wows_autopilot.port_flow import PortPreparationBlocked, PortFlow
from wows_autopilot.ship_identity import SHIP_CHOICES
from wows_autopilot.task_focus import DutyMenuInput


class NativeEntryTests(TestCase):
    def setUp(self):
        ext=external.ExternalTasks()
        ext.setUp()
        self.addCleanup(ext.doCleanups)
        self.ext=ext
        self.mod=ext.load()
        self.mod.session='1970-01-01 00:00:00'
        self.mod.selection_entity=99
        self.ext.ui.hasComponent.return_value=True
        self.mod.prefs=(False,False,True,10,55,0)
        self.mod.prefs_ready=True
        self.ticket='f'*24
        self.channel=DutyHandoff.create()
        self.addCleanup(self.channel.close)
        env=patch.dict(os.environ, {ENV:self.channel.name,'WOWS_AUTO_TASK':'1'})
        env.start()
        self.addCleanup(env.stop)
        clock=Clock()
        self.io=DutyMenuInput(FakeBackend(),Mock(),clock=lambda:clock.now,sleep=clock.sleep)
        self.addCleanup(self.io.handoff.close)
        self.io.click=Mock(side_effect=AssertionError('unexpected pointer'))
        self.ocr=Mock(side_effect=AssertionError('unexpected OCR'))

    def make_dock(self,mode,choice,external_mode):
        test=login.NativeStartupTests()
        test.setUp()
        self.addCleanup(test.doCleanups)
        self.t=t=test.t
        m=self.mod
        m.external=external_mode
        m.queue_receipt=None
        m.last_request=m.next_request=0
        m.selection_clear=True
        m.root=str(t.flow.task.parent)
        t.flow.dock_ticket=self.ticket
        self.receipt=t.root/'attempt.json'
        self.mailbox=t.flow.task.with_name('port-request.json')
        self.card=t.flow.task.with_name('auto-task-daemon.json')
        m.daily_plan=[dict(mode=mode,ship_choice=choice,count=10)]
        t.flow.duty_step=step_at(m.daily_plan,0)
        t.flow.mode=mode
        m.ship_choice=choice
        ship=SHIP_CHOICES[choice]
        t.ship(ship)
        t.mode.update(type=MODE_TYPES[mode],battleTypeGameParamId=MODE_IDS[mode])
        t.fields['inventory']=dict(ships=[dict(id=ship,locked=False)],
           modes=[dict(type=MODE_TYPES[mode],battleTypeGameParamId=MODE_IDS[mode],event='PCVE027',status=0)])
        t.fields.pop('stage',None)
        t.head.side_effect=AssertionError('unexpected header')
        m.allowed_selection.__globals__['dock']=NS(getActiveShipId=lambda:ship)
        groups=dict(windowManager=[dict(windowManager=NS(windowQueue=['ChatNotificationsPanel']))],
            gamefaceGlobalState=[dict(gamefaceGlobalState=NS(gamefaceHasControl=False))],
            route=[dict(route=NS(name=n,isActive=b))for n,b in t.flags.items()],
            loginProgress=[dict(loginProgress=NS(isConnected=True,doneLoading=True))],
            shipSelection=[dict(shipSelection=NS(currentShipId=ship,isFitForBattleType=True))],
            battleType=[dict(battleType=NS(**t.mode,fightButtonReasons=[]))],
            ownShip=[dict(ship=NS(id=ship),ownShip=NS(isLocked=False))])
        m.cc=NS(**{k:k for k in list(groups)+['ship','mods_DataComponent']})
        self.ext.hub.getEntityCollections.side_effect=lambda name:groups.get(name,[])
        self.groups=groups
        self.sent=[]
        self.ext.ui.updateUiElementData.side_effect=lambda _,op:self.sent.append(dict(op))
        self.advance(change=True)

    def advance(self,delay=0.,change=False):
        t=self.t
        if not self.mailbox.exists():
            t.publish(change)
        else:
            t.now+=delay
        self.ext.now=datetime.datetime(1970,1,1)+datetime.timedelta(seconds=t.now)
        self.card.write_text(json.dumps(dict(session=self.mod.session,running=True,at=t.now-.025,
          dock_start=dict(ticket=self.ticket,serial=0,run=55,halt=0,step=t.flow.duty_step))))
        if self.mailbox.exists():
            self.last_request=json.loads(self.mailbox.read_bytes())
            self.mod.port_selection(t.now)
        self.mod.write()

    def perform(self,advance=None):
        with patch('tools.queue_asymmetric_port.time.sleep',side_effect=advance or self.advance), \
             patch('wows_autopilot.error_log.startup',Mock()):
            process_port('test-capture',self.receipt,self.io,self.io.backend,Mock(),self.ocr,
                         flow=self.t.flow,staged_return=True,header=self.t.head,timeout=2)

    def test_same_action_for_both_entry_modes_and_schedules_without_pixels(self):
        for mode in (ASYM,COOP):
            for ext in (True,False):
                with self.subTest(mode=mode,external=ext):
                    self.make_dock(mode,10,ext)
                    self.perform()
                    self.assertEqual(self.sent,[dict(shipId=0,modeId=0,joinBattle=1,openDaily=0,openPort=0)])
                    self.assertEqual(self.mod.queue_receipt['state'],'dispatched')
                    self.mod.submit_battle(self.last_request)
                    self.assertEqual(len(self.sent),1)
                    self.assertTrue(self.channel.submitted)
                    self.ocr.assert_not_called()
                    self.t.head.assert_not_called()
                    self.io.click.assert_not_called()
                    self.assertFalse(self.mailbox.exists())
                    log=json.loads(self.receipt.read_bytes())
                    self.assertEqual(log['detector'],'native_dock')
                    self.assertIsNone(log['point'])
                    self.assertEqual(log['origin']['duty_mode'],mode)
                    self.assertEqual(log['selected_ship_id'],SHIP_CHOICES[10])

    def test_focus_is_not_a_queue_and_release_is_rechecked_in_both_modes(self):
        from wows_autopilot.duty_ime import State
        for external_mode in (True,False):
            for conversion in (0,1025):
                with self.subTest(external=external_mode,conversion=conversion):
                    self.make_dock(ASYM,10,external_mode)
                    self.mod.focus_receipt=None
                    dev=Mock()
                    initial=State(11,22,33,0x804,44,conversion,True)
                    closed=initial._replace(conversion=0,opened=False)
                    dev.read.side_effect=[initial,initial._replace(conversion=0),closed,closed]
                    self.io.backend.binding=NS(hwnd=11,pid=22)
                    with patch('wows_autopilot.windows_input.Win32Backend',FakeBackend), \
                         patch('wows_autopilot.duty_ime.GameIME',return_value=dev):
                        self.perform()
                    self.assertEqual([p.get('focusPhase') for p in self.sent if p.get('focusPhase')],[1,2])
                    self.assertEqual([p['joinBattle'] for p in self.sent if p.get('joinBattle')],[1])
                    self.assertEqual(dev.read.call_count,4)
                    self.assertFalse(self.mailbox.exists())
                    self.io.click.assert_not_called()

    def test_closed_and_unrelated_layout_never_take_focus(self):
        from wows_autopilot.duty_ime import State
        for prior in (None,State(11,22,33,0x804,44,0,False)):
            with self.subTest(prior=prior):
                self.make_dock(ASYM,10,True)
                dev=Mock()
                dev.read.return_value=prior
                dev.identity.return_value=None
                self.io.backend.binding=NS(hwnd=11,pid=22)
                with patch('wows_autopilot.windows_input.Win32Backend',FakeBackend), \
                     patch('wows_autopilot.duty_ime.GameIME',return_value=dev):
                    self.perform()
                self.assertEqual([p['joinBattle'] for p in self.sent],[1])
                self.assertIsNone(self.mod.focus_receipt)

    def test_dock_focus_is_single_use_and_releases_after_halt(self):
        self.make_dock(ASYM,10,True)
        t=self.t
        request=dict(action='prepare_input',from_ship=SHIP_CHOICES[10],from_mode=t.mode['battleTypeGameParamId'],
                     from_type=t.mode['type'],session=self.mod.session,ticket=self.ticket,serial=0,
                     at=t.now,step=t.flow.duty_step)
        self.mod.submit_battle(request)
        self.mod.submit_battle(request)
        self.mod.submit_battle(dict(request,action='queue'))
        self.assertEqual([p['focusPhase'] for p in self.sent],[1])
        self.mod.prefs=(*self.mod.prefs[:5],1)
        self.mod.port_selection(self.mod.release_focus_at+.01)
        self.mod.submit_battle(dict(request,action='queue'))
        self.assertEqual([p['focusPhase'] for p in self.sent],[1,2])
        self.assertFalse(any(p['joinBattle'] for p in self.sent))

    def test_open_english_cannot_pass_or_consume_queue_reservation(self):
        from wows_autopilot.duty_ime import State
        self.make_dock(ASYM,10,True)
        dev=Mock()
        dev.read.return_value=State(11,22,33,0x804,44,0,True)
        self.io.backend.binding=NS(hwnd=11,pid=22)
        clock=iter(i*.1 for i in range(200))
        with patch('wows_autopilot.windows_input.Win32Backend',FakeBackend), \
             patch('wows_autopilot.duty_ime.GameIME',return_value=dev), \
             patch('wows_autopilot.port_flow.time.monotonic',side_effect=lambda:next(clock) if self.mailbox.exists() else 0.):
            with self.assertRaisesRegex(PortPreparationBlocked,'dock_ime_unconfirmed'):
                self.perform()
        self.assertFalse(self.receipt.exists())
        self.assertFalse(self.mailbox.exists())
        self.assertFalse(any(p['joinBattle'] for p in self.sent))
        self.assertFalse(self.channel.submitted)

    def open_page(self,page):
        """The client reports another tab. Its own route action returns to the dock.

        The client merges new UI data into the old, and acts on a change only.
        """
        flags=self.t.flags
        data={}
        flags.update({page:True,'main':False})
        def routes():
            self.groups['route']=[dict(route=NS(name=n,isActive=b)) for n,b in flags.items()]
        routes()
        def apply(_,op):
            self.sent.append(dict(op))
            before=data.get('openPort')
            data.update(op)
            if before!=1 and data.get('openPort')==1:
                flags.update({page:False,'main':True})
                routes()
                self.returned=True
        self.returned=False
        self.ext.ui.updateUiElementData.side_effect=apply
        self.advance(change=True)

    def leave_page(self,delay=0.):
        before=self.returned
        self.advance(delay)
        if self.returned and not before:
            self.mailbox.unlink()
            self.advance(change=True)

    def test_start_on_another_port_tab_returns_to_the_dock_then_queues(self):
        # The observer does not record the clan tab by name.
        for page in ('management','exterior','research','profile','clans'):
            for ext in (True,False):
                with self.subTest(page=page,external=ext):
                    self.make_dock(ASYM,10,ext)
                    self.open_page(page)
                    self.perform(self.leave_page)
                    sent=[op for op in self.sent if any(op.values())]
                    self.assertEqual(sent,[dict(shipId=0,modeId=0,openPort=1,openDaily=0,joinBattle=0),
                                           dict(shipId=0,modeId=0,openPort=0,openDaily=0,joinBattle=1)])
                    self.assertEqual(self.mod.queue_receipt['state'],'dispatched')
                    self.io.click.assert_not_called()
                    self.ocr.assert_not_called()

    def test_every_return_reaches_the_client_in_one_session(self):
        self.make_dock(ASYM,10,True)
        t=self.t
        self.open_page('management')
        for _ in range(3):
            self.returned=False
            t.flags.update(main=False,management=True)
            self.groups['route']=[dict(route=NS(name=n,isActive=b)) for n,b in t.flags.items()]
            self.refresh()
            self.mailbox.write_text(json.dumps(dict(action='port',session=self.mod.session,
                                                    serial=self.mod.battle_seq,at=t.now)))
            self.advance(.2)
            self.assertTrue(self.returned)
            self.mailbox.unlink()
            t.now+=.2
            self.mod.port_selection(t.now)

    def test_game_refuses_to_leave_matchmaking_dialogs_scenes_or_the_dock_itself(self):
        request=dict(action='port')
        for change in (None,'main','balancer','battle_type_chooser_show','window','gameface','division','scene'):
            with self.subTest(change=change):
                self.make_dock(ASYM,10,True)
                flags=self.t.flags
                flags.update(main=False,management=True)
                if change in flags:flags[change]=True
                if change=='scene':flags.update(port=False,management=False,shipyard=True)
                self.groups['route']=[dict(route=NS(name=n,isActive=b)) for n,b in flags.items()]
                if change=='window':self.groups['windowManager'][0]['windowManager'].windowQueue.append('Dialog')
                if change=='gameface':self.groups['gamefaceGlobalState'][0]['gamefaceGlobalState'].gamefaceHasControl=True
                if change=='division':self.groups['division']=[{}]
                allowed=self.mod.allowed_selection(request)
                self.assertEqual(allowed,dict(shipId=0,modeId=0,openPort=1) if change is None else None)

    def refresh(self,change=True):
        """A new heartbeat, without letting the client read a pending request."""
        self.t.publish(change)
        self.ext.now=datetime.datetime(1970,1,1)+datetime.timedelta(seconds=self.t.now-.01)
        card=json.loads(self.card.read_bytes())
        self.card.write_text(json.dumps(dict(card,at=self.t.now)))
        self.mod.write()

    def test_unconfirmed_or_reopened_page_is_never_requested_twice(self):
        self.make_dock(ASYM,10,True)
        t=self.t
        self.open_page('management')
        self.refresh();t.observe();self.refresh(False)
        action=t.observe()
        self.assertEqual(action,('native_port',None))
        t.flow.send_selection(action,Mock())
        self.assertNotIn('from_ship',json.loads(self.mailbox.read_bytes()))
        self.refresh(False)
        self.assertEqual(t.observe(),port.WAIT)
        t.now+=12
        self.refresh(False)
        with self.assertRaisesRegex(PortPreparationBlocked,'unconfirmed_native_port'):t.observe()
        # Confirmed once. Reopening a page keeps the former wait.
        t.flags.update(main=True,management=False);t.flow.native_pending=None
        self.refresh();t.observe()
        t.flags.update(main=False,management=True)
        for _ in range(3):
            self.refresh()
            self.assertEqual(t.observe(),port.WAIT)

    def test_page_behind_matchmaking_or_a_dialog_is_left_alone(self):
        from wows_autopilot.port_preparation import native_home
        self.make_dock(ASYM,10,True)
        t=self.t
        t.flags.update(main=False,management=True)
        window=t.fields['windowManager']['rows'][0]['windows']
        self.refresh()
        self.assertEqual(native_home(*t.flow.read()),('native_port',None))
        for target,change in ((t.flags,dict(balancer=True)),(t.flags,dict(battle_type_chooser_show=True)),
                (window,dict(top='ModalWindow')),(t.fields,dict(division='present')),
                (t.fields,dict(preparing_for_battle=True)),(t.flags,dict(port=False,management=False))):
            with self.subTest(change=change),patch.dict(target,change):
                self.refresh()
                self.assertIsNone(native_home(*t.flow.read()))

    def test_overlay_or_selection_change_on_final_mod_tick_rejects_the_ticket(self):
        for change in ('ship','type','division','reason','overlay','lock','survey','login'):
            with self.subTest(change=change):
                self.make_dock(ASYM,10,True)
                groups=self.groups
                if change=='ship':groups['shipSelection'][0]['shipSelection'].currentShipId=SHIP_CHOICES[1]
                if change=='type':groups['battleType'][0]['battleType'].type='RandomBattle'
                if change=='division':groups['division']=[{}]
                if change=='reason':groups['battleType'][0]['battleType'].fightButtonReasons.append(1)
                if change=='overlay':groups['windowManager'][0]['windowManager'].windowQueue.append('OtherPanel')
                if change=='lock':groups['ownShip'][0]['ownShip'].isLocked=True
                if change=='survey':groups['surveyData']=[{}]
                if change=='login':groups['loginProgress'][0]['loginProgress'].isConnected=False
                with self.assertRaisesRegex(PortPreparationBlocked,'native_start_rejected'):
                    self.perform()
                self.assertFalse(self.receipt.exists())
                self.assertEqual(self.sent,[])
                self.io.click.assert_not_called()

    def test_no_double_enrollment_on_missing_receipt(self):
        self.make_dock(COOP,10,False)
        self.perform(lambda dt:self.advance(dt)if not self.mailbox.exists()else None)
        self.assertTrue(self.receipt.exists())
        self.assertFalse(self.mailbox.exists())
        self.io.click.assert_not_called()
        self.assertEqual(self.sent,[])
        with self.assertRaises(FileExistsError):
            self.perform()

    def test_session_and_plan_bound_permit(self):
        self.make_dock(ASYM,10,True)
        self.perform()
        self.sent.clear()
        q=self.last_request
        self.mod.queue_receipt=None
        for replacement in (dict(ticket='0'*24),dict(serial=1),dict(session='foreign'),
                            dict(step=dict(q['step'],offset=1))):
            self.mod.submit_battle(dict(q,**replacement))
        self.mod.prefs=(False,False,True,10,55,1)
        self.mod.submit_battle(q)
        self.assertFalse(self.sent)

    def test_late_dock_permit_or_stop_never_releases_a_visual_click(self):
        self.make_dock(ASYM,10,False)
        t=self.t
        original=self.card.read_bytes()
        for patch_ in ({'ticket':'x'*24},{'serial':1},{'run':56},{'halt':1},{'step':{}}):
            card=json.loads(original)
            card['dock_start'].update(patch_)
            self.card.write_text(json.dumps(card))
            self.assertIsNone(t.flow.read())
        self.card.write_text('{')
        self.assertIsNone(t.flow.read())
        self.card.write_bytes(original)
        self.assertIsNotNone(t.flow.read())
        t.now+=4
        self.assertIsNone(t.flow.read())
        self.assertEqual(self.sent,[])
        self.t.head.assert_not_called()
        self.io.click.assert_not_called()


class NativeReturnTests(TestCase):
    def test_reactivation_must_not_dismiss_a_new_window(self):
        from tools.queue_asymmetric_port import recover_results_focus
        for lost in (None,(8,10.)):
            flow=Mock()
            flow.unchanged_results.side_effect=[(8,10.),lost,None]
            flow.clock.return_value=10.
            backend=Mock()
            backend.refresh_game_activation.return_value=dict(restored=True)
            io=Mock()
            with patch('tools.queue_asymmetric_port.time.sleep'),patch('time.monotonic',return_value=11.):
                recover_results_focus(flow,io,backend,Mock(),(8,10.),20.)
            io.key_pulse.assert_not_called()
            io.click.assert_not_called()

    def test_unacknowledged_departure_cannot_schedule_another_match(self):
        owner=recovery.VerifiedReturnTests()
        owner.setUp()
        self.addCleanup(owner.doCleanups)
        owner.state['in_battle']=False
        d=owner.d
        d.schedule_replay=Mock()
        owner.reap('next_battle',0,json.dumps(dict(completion='battle_inactive_outcome_unverified',
            accepted_decisions=719,departure_feedback=dict(neutral_since_start=True,unanswered_steps=156))))
        self.assertTrue(d.task['departure_blocked'])
        self.assertTrue(d.task['final_port'])
        self.assertFalse(d.task.get('switch_port'))
        owner.reap('final_port',0,json.dumps(dict(verified_port=True,queue_clicks=0,battle_serial=2)))
        self.assertIsNone(d.task)
        self.assertIn('船钟',d.result)
        self.assertIn('已回港',d.result)

    def test_confirmed_departure_after_delay_keeps_duty_alive(self):
        owner=recovery.VerifiedReturnTests()
        owner.setUp()
        self.addCleanup(owner.doCleanups)
        d=owner.d
        d.schedule_replay=Mock()
        owner.reap('next_battle',0,json.dumps(dict(completion='own_ship_destroyed',
            departure_feedback=dict(neutral_since_start=False,unanswered_steps=6))))
        self.assertFalse(d.task.get('departure_blocked'))
        self.assertFalse(d.task.get('final_port'))
        self.assertEqual(d.task['completed'],3)

    def test_unchanged_results_need_two_new_heartbeats_and_only_one_recovery(self):
        t=port.FlowTests()
        t.setUp()
        self.addCleanup(t.doCleanups)
        t.publish_result(323)
        seq=323
        io=Mock(spec=DutyMenuInput)
        io.focus=NS(owner='s',require_task=lambda:True)
        backend=Mock()
        backend.refresh_game_activation.return_value=dict(restored=True)
        attempts=[]
        def send(check):
            check()
            attempts.append(seq)
        def step(seconds):
            nonlocal seq
            seq+=1
            if seq>360:raise AssertionError('loop')
            if seq>=340:t.publish_result(seq,screen=340,port=True)
            else:t.publish_result(seq)
        def key(name,*,duration,before_press):
            self.assertEqual(name,'escape')
            send(before_press)
        io.key_pulse.side_effect=key
        with patch('tools.queue_asymmetric_port.time.sleep',side_effect=step):
            process_port(None,None,io,backend,Mock(),self.fail,return_only=True,
                         close_results=send,flow=t.flow)
        self.assertEqual(len(attempts),2)
        self.assertGreaterEqual(attempts[1]-attempts[0],8)
        backend.refresh_game_activation.assert_called_once_with()
        io.click.assert_not_called()
        self.assertIsNone(t.flow.pending)

    def test_stale_or_changed_result_cannot_recover(self):
        t=port.FlowTests()
        t.setUp()
        self.addCleanup(t.doCleanups)
        t.publish_result(323)
        t.flow.observe(self.fail,return_only=True,idle_close=True)
        t.publish_result(324)
        action=t.flow.observe(self.fail,return_only=True,idle_close=True)
        t.flow.guard(action)
        t.publish_result(325)
        self.assertIsNone(t.flow.unchanged_results())
        t.publish_result(331)
        self.assertTrue(t.flow.unchanged_results())
        for kw in (dict(warning=1),dict(serial=2),dict(balancer=True)):
            t.publish_result(332,**kw)
            self.assertIsNone(t.flow.unchanged_results())
        t.publish_result(342)
        self.assertIsNone(t.flow.unchanged_results())

    def test_verified_results_go_to_return_before_any_reentry_worker(self):
        t=port.FlowTests()
        t.setUp()
        self.addCleanup(t.doCleanups)
        t.publish_result(325)
        current=t.flow.read(terminal=True)
        owner=recovery.VerifiedReturnTests()
        owner.setUp()
        self.addCleanup(owner.doCleanups)
        d=owner.d
        owner.state.update(in_battle=False,battle_seq=1,guard=False)
        d.dead_exit=d.battle_key=d.exit_origin=('s',1)
        d.state=Mock(return_value=owner.state)
        d.rebind=Mock(return_value=True)
        d.launch=Mock()
        d.outside_intervention=Mock(return_value=None)
        daemon.game_window.return_value=(22,42)
        daemon.PortFlow.installed.return_value=NS(build='13699633',read=lambda **kw:current)
        with patch.object(daemon.time,'time',return_value=t.now):
            d.step()
            d.launch.assert_not_called()
            self.assertEqual(d.task['reentry_via_port'],'verified_results_window')
            d.step()
            d.launch.assert_called_once_with('final_port')
            d.step()
            d.launch.assert_called_once_with('final_port')
            owner.reap('final_port',0,json.dumps(dict(verified_port=True,queue_clicks=0,battle_serial=1)))
            self.assertFalse(d.task.get('final_port'))
            self.assertEqual(d.task['completed'],2)
            d.next_launch=d.settle_until=0.
            d.step()
            d.launch.assert_called_with('next_battle')
            self.assertEqual(d.launch.call_count,2)

    def drill(self,width,height,scale,show_survey,port_under_results):
        t=port.FlowTests()
        t.setUp()
        self.addCleanup(t.doCleanups)
        t.publish_result(323)
        current=-1  # First 323, then 324/325. The recorded survey opens on 326.
        dock_seq=340
        sent=[]
        phase='results'
        def publish():
            nonlocal current,dock_seq
            current+=1
            if current>58:raise AssertionError('stuck in '+phase)
            if phase=='results':
                t.publish_result(323+current,port=port_under_results)
            elif phase=='survey':
                t.publish_interposed_survey(max(326,323+current))
            else:
                t.publish_result(dock_seq,screen=340,port=True)
                dock_seq+=1
            data=json.loads(t.flow.path.read_bytes())
            fields=data['changes'][-1]['fields']
            fields['port_routes']['flags'].update(main=True,battle_type_chooser_show=False,
                                                   battle_type_chooser_hide=True)
            if width:
                fields['stage']=dict(state='observed',count=1,rows=[dict(width=round(width/scale),
                    height=round(height/scale),widthNotScaled=width,heightNotScaled=height,scale=scale)])
            else:
                fields.pop('stage',None)
            t.flow.path.write_text(json.dumps(data))
        def press(key,*,duration,before_press):
            nonlocal phase
            self.assertEqual(key,'escape')
            before_press()
            sent.append(phase)
            phase='survey' if phase=='results' and show_survey else 'dock'
        publish()
        snapshot=t.flow.read(terminal=True)[0]
        self.assertTrue(PortFlow.can_close_results(snapshot,now=t.now,build=t.flow.build))
        t.io.key_pulse.side_effect=press
        def advance(dt):
            publish()
        fail=Mock(side_effect=AssertionError('no pixels on this path'))
        with patch('tools.queue_asymmetric_port.time.sleep',side_effect=advance), \
             patch('tools.queue_asymmetric_port.time.monotonic',side_effect=lambda:t.now), \
             patch('tools.queue_asymmetric_port.port_reader',return_value=fail):
            receipt=finish_in_port(1,t.flow,t.io,Mock(),Mock(),lambda:t.flow.read(terminal=True),
                                   fail,fail,clock=lambda:t.now,pause=advance)
        self.assertEqual(receipt,dict(verified_port=True,queue_clicks=0,battle_serial=1))
        self.assertEqual(sent,['results','survey'] if show_survey else ['results'])
        t.io.click.assert_not_called()
        fail.assert_not_called()

    def test_results_and_late_survey_never_depend_on_stage_or_dpi(self):
        for i,(w,h,s) in enumerate(((0,0,1),(854,480,1),(1280,960,1),(1440,900,1),
                (1600,900,1.25),(1920,1083,1.25),(2400,1350,1.25),(2560,1440,1.5),
                (3440,1440,1.25),(3840,2160,2),(7680,4320,3))):
            for survey in (False,True):
                with self.subTest(width=w,height=h,scale=s,survey=survey):
                    self.drill(w,h,s,survey,i%2==1)

    def test_covered_dock_is_never_evidence_of_success_by_itself(self):
        t=port.FlowTests()
        t.setUp()
        self.addCleanup(t.doCleanups)
        t.publish_result(323,port=True)
        sample=t.flow.read(terminal=True)[0]
        self.assertFalse(PortFlow.can_close_results(sample,now=t.now,build=t.flow.build))
        flags=sample['changes'][-1]['fields']['port_routes']['flags']
        flags.update(main=True,battle_type_chooser_show=False,battle_type_chooser_hide=True)
        self.assertTrue(PortFlow.can_close_results(sample,now=t.now,build=t.flow.build))
        self.assertFalse(PortFlow.can_close_results(sample,now=t.now+3,build=t.flow.build))
        for changes in (dict(balancer=True),dict(main=False),dict(research=True),
                        dict(battle_type_chooser_show=True),dict(ship_preview=True)):
            other=deepcopy(sample)
            other['changes'][-1]['fields']['port_routes']['flags'].update(changes)
            self.assertFalse(PortFlow.can_close_results(other,now=t.now,build=t.flow.build))
