"""Port prep exercises only simulated UI observations and the solver's local mailbox."""
import json
from unittest import TestCase
from tests.menu_transport import deliver_menu_press
from unittest.mock import Mock,patch
from tests import test_service_sessions as sessions, test_port_preparation as port
from tools.queue_asymmetric_port import process_port
from wows_autopilot.ship_identity import SCHLIEFFEN,VON_ZUCKERHOFF
from wows_autopilot.port_preparation import native_selection
from wows_autopilot.port_flow import PortPreparationBlocked

class NativeStartupTests(TestCase):
    def setUp(self):
        t=self.t=port.PreparePortTests()
        t.setUp()
        self.addCleanup(t.doCleanups)
        t.flow.native=True
        t.fields['inventory']=dict(ships=[dict(id=SCHLIEFFEN,locked=False),dict(id=VON_ZUCKERHOFF,locked=False)],
          modes=[dict(type='EventBattle',event='PCVE058',battleTypeGameParamId=4233997232,status=0),
                 dict(type='EventBattle',event='PCVE027',battleTypeGameParamId=4266503088,status=0)])
        self.choice=1
        self.box=t.flow.task.with_name('port-request.json')

    def tick(self,change=True):
        t=self.t
        t.publish(change)
        data=json.loads(t.flow.task.read_bytes())
        data.update(ship_choice=self.choice,native_selection=1)
        t.flow.task.write_text(json.dumps(data))

    def test_splash_before_unrelated_mode_and_offscreen_ship(self):
        t=self.t
        t.ship(1234)
        t.mode.update(type='CooperativeBattle',battleTypeGameParamId=0)
        window=t.fields['windowManager']['rows'][0]['windows']
        window['top']='ModalWindowAlmanacs'
        self.tick()
        actions=[]
        io=Mock()
        def press(key,*,before_press,**kwargs):
            before_press()
            self.assertEqual(key,'escape')
            actions.append(key)
            window['top']='ChatNotificationsPanel'
            self.tick()
        io.key_pulse.side_effect=press
        def advance(_):
            if t.seq>65:raise AssertionError('stuck during preparation')
            if not self.box.exists():return self.tick(False)
            req=json.loads(self.box.read_bytes())
            if req['action'] in actions:return self.tick(False)
            actions.append(req['action'])
            if req['action']=='mode':
                t.mode.update(type='EventBattle',battleTypeGameParamId=4266503088)
            else:
                self.assertEqual(req['ship'],SCHLIEFFEN)
                t.ship(req['ship'])
            self.tick()
        with patch('tools.queue_asymmetric_port.time.sleep',side_effect=advance):
            receipt=process_port(None,None,io,Mock(),Mock(),Mock(side_effect=AssertionError('OCR')),
                flow=t.flow,staged_return=True,header=t.head,preview=True)
        self.assertEqual(actions,['escape','mode','ship'])
        self.assertEqual(receipt['ship'],SCHLIEFFEN)
        self.assertEqual(receipt['queue_clicks'],0)
        io.click.assert_not_called()

    def test_explicit_preference_wins_over_active_supported_ship(self):
        t=self.t
        t.ship(SCHLIEFFEN)
        self.choice=2
        self.tick()
        self.assertEqual(native_selection(*t.flow.read(),2),('native_ship',VON_ZUCKERHOFF))
        self.assertIsNone(native_selection(*t.flow.read(),0))
        t.fields['inventory']['ships'].pop()
        self.tick()
        self.assertEqual(native_selection(*t.flow.read(),2)[0],'wait_for_ship')

    def test_fleet_choice_matches_exact_available_id_without_substitution(self):
        from wows_autopilot.ship_identity import SHIP_CHOICES
        t=self.t
        t.ship(SCHLIEFFEN)
        t.fields['inventory']['ships']=[dict(id=v,locked=False) for v in SHIP_CHOICES[1:] if v is not None]
        self.tick()
        from wows_autopilot.duty_plan import ASYM,allowed_ship
        for position,param in enumerate(SHIP_CHOICES[3:],3):
            sample,row=t.flow.read()
            if param is None:
                with self.assertRaises(RuntimeError):native_selection(sample,row,position)
                continue
            if not allowed_ship(param,ASYM):
                with self.assertRaises(ValueError):native_selection(sample,row,position)
                continue
            self.assertEqual(native_selection(sample,row,position),('native_ship',param))
            for v in sample['changes'][-1]['fields']['inventory']['ships']:
                if v['id']==param:v['locked']=True
            self.assertEqual(native_selection(sample,row,position),('wait_for_ship',None))
        with self.assertRaises(RuntimeError):native_selection(*t.flow.read(),len(SHIP_CHOICES))

    def test_unknown_event_cannot_replace_asymmetric(self):
        t=self.t
        t.fields['inventory']['modes'].reverse()
        t.mode.update(type='RandomBattle',battleTypeGameParamId=0)
        self.tick()
        self.assertEqual(native_selection(*t.flow.read(),0),('native_mode',4266503088))
        for patch_fields in [dict(status=1),dict(event='PCVE058'),dict(battleTypeGameParamId=123)]:
            with patch.dict(t.fields['inventory']['modes'][0],patch_fields):
                self.tick()
                self.assertEqual(native_selection(*t.flow.read(),0)[0],'wait_for_mode')

    def test_unsupported_dock_ship_that_disables_the_mode_is_replaced_first(self):
        # User report 2026-12-23: tier V Hill was active after an account change.
        hill=3765319664
        t=self.t
        event=t.fields['inventory']['modes'][1]
        for status in (1,2,3):
            for kind,param in (('RandomBattle',0),('EventBattle',4266503088)):
                with self.subTest(status=status,kind=kind):
                    t.ship(hill);t.mode.update(type=kind,battleTypeGameParamId=param)
                    event['status']=status
                    self.tick()
                    self.assertEqual(native_selection(*t.flow.read(),2),('native_ship',VON_ZUCKERHOFF))
                    # A supported ship cannot be the cause: the closed mode still stops the task.
                    t.ship(VON_ZUCKERHOFF);self.tick()
                    for choice in (0,1,2):
                        self.assertEqual(native_selection(*t.flow.read(),choice),('wait_for_mode',None))
        t.ship(hill);t.fields['inventory']['ships'].pop();self.tick()
        self.assertEqual(native_selection(*t.flow.read(),2),('wait_for_ship',None))
        t.fields['inventory']['modes'].remove(event);self.tick()
        self.assertEqual(native_selection(*t.flow.read(),2),('wait_for_mode',None))

    def test_ship_then_mode_reaches_the_queue_and_a_closed_mode_still_blocks(self):
        for reopened in (True,False):
            with self.subTest(reopened=reopened):
                self.setUp()
                t=self.t;self.choice=2;reports=[];t.flow.report=reports.append
                event=t.fields['inventory']['modes'][1];event['status']=3
                t.ship(3765319664);t.mode.update(type='RandomBattle',battleTypeGameParamId=0)
                self.tick();actions=[]
                def advance(_):
                    if t.seq>90:raise AssertionError('stuck during preparation')
                    if not self.box.exists():return self.tick(False)
                    req=json.loads(self.box.read_bytes())
                    if req['action'] in actions:return self.tick(False)
                    actions.append(req['action'])
                    if req['action']=='ship':
                        t.ship(req['ship'])
                        if reopened:event['status']=0
                    else:t.mode.update(type='EventBattle',battleTypeGameParamId=4266503088)
                    self.tick()
                io=Mock()
                def run():
                    with patch('tools.queue_asymmetric_port.time.sleep',side_effect=advance):
                        return process_port(None,None,io,Mock(),Mock(),Mock(side_effect=AssertionError('OCR')),
                            flow=t.flow,staged_return=True,header=t.head,preview=True)
                if reopened:
                    self.assertEqual(run()['ship'],VON_ZUCKERHOFF)
                    self.assertEqual(actions,['ship','mode'])
                else:
                    with self.assertRaisesRegex(PortPreparationBlocked,'wait_for_mode'):run()
                    self.assertEqual(actions,['ship'])
                    self.assertIn('wait_for_mode ship=%d mode=RandomBattle status=[3]'%VON_ZUCKERHOFF,reports)
                io.click.assert_not_called()

    def test_switching_preference_or_session_cannot_repeat_command(self):
        t=self.t
        t.ship(1234)
        self.tick()
        t.observe()
        self.tick(False)
        action=t.observe()
        t.flow.send_selection(action,Mock())
        with self.assertRaises(RuntimeError):t.flow.send_selection(action,Mock())
        self.choice=2
        self.tick(False)
        with self.assertRaises(RuntimeError):t.observe()

    def test_late_settings_are_consumed_once(self):
        s=sessions.ServiceSessions()
        s.setUp()
        self.addCleanup(s.doCleanups)
        s.heartbeat(login=False)
        s.state.write_text(json.dumps(dict(json.loads(s.state.read_text()),prefs_ready=False)))
        s.step(0)
        s.heartbeat(login=True)
        s.step(1)
        s.step(2.5)
        s.step(5)
        s.service.start_task.assert_called_once()
        self.assertEqual(s.service.start_task.call_args.args[1],'login')

    def test_reservation_carries_confirmed_ship_even_when_already_selected(self):
        t=self.t
        t.ship(SCHLIEFFEN)
        self.tick()
        receipt=t.root/'attempt.json'
        io=Mock()
        io.click.side_effect=deliver_menu_press
        with patch('tools.queue_asymmetric_port.time.sleep',side_effect=lambda _:self.tick(False)):
            process_port('trial',receipt,io,Mock(),Mock(),Mock(side_effect=AssertionError('OCR')),
                         flow=t.flow,staged_return=True,header=t.head)
        self.assertEqual(json.loads(receipt.read_bytes())['selected_ship_id'],SCHLIEFFEN)
        io.click.assert_called_once()

    def test_promo_then_rewards_each_get_one_escape(self):
        t=self.t
        t.ship(SCHLIEFFEN)
        window=t.fields['windowManager']['rows'][0]['windows']
        stack=['ModalWindowDailyRewardsSplashScreen','ModalWindowAlmanacs','ChatNotificationsPanel']
        window['top']=stack[0]
        io=Mock()
        self.tick()
        def press(key,before_press,**kw):
            before_press()
            stack.pop(0)
            window['top']=stack[0]
            self.tick()
        def advance(_):
            if t.seq>65:raise AssertionError('stuck')
            self.tick(False)
        io.key_pulse.side_effect=press
        with patch('tools.queue_asymmetric_port.time.sleep',side_effect=advance):
            process_port(None,None,io,Mock(),Mock(),Mock(side_effect=AssertionError('OCR')),
                         flow=t.flow,staged_return=True,header=t.head,preview=True)
        self.assertEqual([c.args[0] for c in io.key_pulse.call_args_list],['escape','escape'])
        io.click.assert_not_called()

    def test_unavailable_does_not_fall_back_to_the_current_ship(self):
        from wows_autopilot.port_flow import PortPreparationBlocked
        t=self.t
        t.ship(SCHLIEFFEN)
        self.choice=2
        t.fields['inventory']['ships'][1]['locked']=True
        self.tick()
        t.observe()
        t.now+=7
        self.tick(False)
        with self.assertRaisesRegex(PortPreparationBlocked,'wait_for_ship'):t.observe()
        t.head.assert_not_called()
        t.visual.assert_not_called()
        self.assertFalse(self.box.exists())

    def test_unavailable_does_not_schedule_another_attempt(self):
        from tools import auto_task_daemon as daemon
        with patch.object(daemon.threading,'Thread'),patch.object(daemon,'OperatorInput'), \
             patch.object(daemon,'STOP',self.t.root/'stop'),patch.object(daemon,'record'):
            owner=daemon.Daemon()
            owner.note=Mock()
            owner.start_task(dict(count=1),'login')
            owner.child_kind='next_battle'
            owner.child=Mock(pid=123)
            owner.child.poll.return_value=1
            owner.child_log=self.t.root/'child.log'
            owner.child_log.write_text(json.dumps(dict(completion='port_preparation_blocked',reason='wait_for_ship'))+'\nCalledProcessError')
            owner.reap({})
            self.assertIsNone(owner.task)
            self.assertIn('指定舰船',owner.result)

    def test_missing_button_evidence_or_foreign_overlay_never_calls_ocr(self):
        t=self.t
        self.tick()
        t.head.return_value=None
        for _ in range(3):
            self.tick(False)
            self.assertEqual(t.observe(),port.WAIT)
        t.fields['windowManager']['rows'][0]['windows']['top']='OtherPanel'
        self.tick()
        for _ in range(3):
            self.tick(False)
            self.assertEqual(t.observe(),port.WAIT)
        t.visual.assert_not_called()

    def test_carousel_switch_and_foreign_mod(self):
        from wows_autopilot.native_carousel import CAROUSEL
        from wows_autopilot import key_settings
        from tests.test_external_tasks import ExternalTasks
        from tools.audit_port_mods import scan
        from wows_autopilot.runtime_paths import build_directory
        build=build_directory()
        if not (build/'idx/gui.idx').is_file():
            self.skipTest('real game UI resources unavailable')
        t=ExternalTasks()
        t.setUp()
        self.addCleanup(t.doCleanups)
        (t.base.parent/'idx').mkdir()
        (t.base.parent/'idx/gui.idx').touch()
        t.settings.parent.mkdir(parents=True)
        original=b'<uss_settings.xml><mods><!-- active mods --></mods></uss_settings.xml>'
        t.settings.write_bytes(original)
        source=key_settings.resources
        carousel=t.base/CAROUSEL
        with patch.object(key_settings,'resources',lambda _,pkg,files:source(build,pkg,files)):
            for mode in ['internal','external','internal','external']:
                t.install(mode)
                self.assertEqual(carousel.exists(),mode=='external')
                settings=t.settings.read_bytes()
                for entry in (b'<xmlfile>../unbound/mods/AutoTask/input.xml</xmlfile>',
                              b'<swffile>../unbound/flash/AutoTaskInput.swf</swffile>'):
                    self.assertEqual(settings.count(entry),1)
                    settings=settings.replace(entry,b'')
                self.assertEqual(settings==original,mode=='external')
                self.assertEqual(b'AutoTaskPort.swf' in settings,mode=='internal')
                self.assertEqual(b'AutoTask/port.xml' in settings,mode=='internal')
                focus=(t.base/'gui/unbound/mods/AutoTask/input.xml').read_bytes()
                self.assertNotIn(b'PortSwitcher',focus)
                self.assertIn(b'UbIMEWidgetInputController',focus)
                self.assertEqual(scan(t.base)['findings'],[])
            carousel.write_bytes(b'third-party edits')
            self.assertTrue(any(x['kind']=='changed_native_carousel' for x in scan(t.base)['findings']))
            with self.assertRaisesRegex(ValueError,'其他模组'):t.install('external')
            t.install('internal')
            self.assertEqual(carousel.read_bytes(),b'third-party edits')
