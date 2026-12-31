"""No desktop. Temporary mod layouts and synthetic game heartbeats only."""
import datetime
from contextlib import ExitStack
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock,patch

import solver
from tools.audit_port_mods import scan


class ExternalTasks(unittest.TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base=Path(folder.name)/'res_mods'
        self.settings=self.base/'gui/uss_settings.xml'
        self.folder=self.base/'PnFMods/AutoTask'
        self.now=datetime.datetime(2026,12,14)

    def install(self,mode):
        with patch.object(solver,'ROOT',Path(self.base.parent)/'solver'):
            import shutil
            for name in ('AutoTask','PortObserver','TelemetryProbe'):
                target=solver.ROOT/'sandbox'/name
                if not target.exists():
                    shutil.copytree(Path(__file__).resolve().parents[1]/'sandbox'/name,target)
            solver.install_mod_files(self.base,control_mode=mode)

    def test_external_never_creates_shared_settings_and_repair_preserves_mode(self):
        self.install('external')
        self.install(None)
        self.assertFalse(self.settings.exists())
        self.assertFalse((self.base/'gui/unbound/mods/AutoTask/port.xml').exists())
        self.assertEqual(scan(self.base)['findings'],[])

    def test_toggle_preserves_unrelated_mod_files_and_detects_real_class_conflicts(self):
        xml=self.base/'gui/unbound/mods/other/panel.xml'
        xml.parent.mkdir(parents=True)
        xml.write_bytes(b'<ui><block className="PortSwitcher"/></ui>')
        before=b'\xef\xbb\xbf<uss_settings.xml><!-- other -->\r\n<mods><xmlfile>../unbound/mods/other/panel.xml</xmlfile></mods></uss_settings.xml>'
        self.settings.write_bytes(before)
        (self.base/'PnFModsLoader.py').write_bytes(b'existing')
        self.install('internal')
        self.install(None)
        self.assertEqual(self.settings.read_bytes().count(b'AutoTask/port.xml'),1)
        self.assertEqual(scan(self.base)['findings'][0]['classes'],['PortSwitcher'])
        self.install('external')
        self.assertEqual(self.settings.read_bytes(),before)
        self.assertFalse((self.base/'gui/unbound/mods/AutoTask/port.xml').exists())
        self.assertFalse((self.base/'gui/unbound/flash/AutoTaskPort.swf').exists())
        self.assertEqual(scan(self.base)['findings'][0]['level'],'info')
        self.assertEqual((self.base/'PnFModsLoader.py').read_bytes(),b'existing')
        self.install('internal')
        self.assertEqual(solver.installed_mode(self.base),'internal')
        self.assertEqual(self.settings.read_bytes().count(b'AutoTaskPort.swf'),1)

    def load(self):
        self.install('external')
        self.ui=Mock()
        self.hub=Mock()
        utils=NS(getModDir=lambda:str(self.folder),isFile=lambda p:Path(p).is_file(),
            jsonEncode=json.dumps,jsonDecode=json.loads,timeNowUTC=lambda:self.now,
            getTimeFromGameStart=lambda:(self.now-datetime.datetime(2026,12,14)).total_seconds())
        return runpy.run_path(str(self.folder/'Main.py'),init_globals=dict(utils=utils,ui=self.ui,
            constants=NS(UiComponents=NS()),dataHub=self.hub,events=NS(),
            callbacks=NS(perTick=lambda fn:1)))['instance']

    def test_daemon_replacement_does_not_reuse_a_command_or_close_no_handle(self):
        mod=self.load()
        path=self.folder/'auto-task-daemon.json'
        path.write_text(json.dumps(dict(session=mod.session,running=False,
            at=mod.read_daemon.__globals__['epoch']())),encoding='utf8')
        with patch.dict(mod.read_daemon.__globals__,{'open':lambda *args:None}):
            self.assertIsNone(mod.read_daemon())
            self.assertIsNone(mod.daily_command())
        self.assertIs(mod.read_daemon()['running'],False)

    def test_damaged_daemon_card_still_publishes_the_open_button_nonce(self):
        mod=self.load()
        mod.external=False
        mod.cc=NS(userPrefs=1,mods_DataComponent=2)
        mod.entity=None
        prefs={'chatBoxWidth':{'gtxap_open':mod.nonce}}
        self.hub.getSingleEntity.return_value={1:NS(userPrefs=prefs)}
        (self.folder/'auto-task-daemon.json').write_text('{')
        mod.publish()
        card=self.ui.addDataComponentWithId.call_args.args[-1]
        self.assertEqual(card['nonce'],mod.nonce)
        self.assertFalse(card['online'])
        mod.read_prefs()
        receipt=json.loads((self.folder/'auto-task-start.json').read_bytes())
        self.assertEqual(receipt['stage'],'panel_requested')
        self.assertFalse(receipt['daemon_recent'])
        self.assertEqual(mod.prefs[4],0)
        (self.folder/'auto-task-daemon.json').write_text(json.dumps(
            dict(at=(self.now-datetime.datetime(1970,1,1)).total_seconds(),status='ready')))
        mod.publish()
        self.assertTrue(self.ui.updateUiElementData.call_args.args[-1]['online'])

    def test_panel_reconnect_does_not_reuse_previous_client_status(self):
        mod=self.load()
        mod.external=False
        mod.cc=NS(mods_DataComponent=1)
        card=self.folder/'auto-task-daemon.json'
        now=(self.now-datetime.datetime(1970,1,1)).total_seconds()
        for session,delta,online in [('old',0,False),(mod.session,-15,False),(mod.session,0,True)]:
            card.write_text(json.dumps(dict(session=session,at=now+delta,status='ready')))
            mod.publish()
            self.assertEqual(mod.published['online'],online)
            self.assertEqual(mod.prefs[4],0)

    def test_saved_unlimited_count_migrates_to_one_without_issuing_a_start(self):
        mod = self.load()
        for saved, expected in ((0, 1), (1, 1), (999, 999)):
            state = dict(schema=1, count=saved, guard=True, login_start=False, exit_when_done=False)
            (self.folder/'external-task.json').write_text(json.dumps(state), encoding='utf8')
            self.assertEqual(mod.external_prefs(), (False, False, True, expected, 0, 0))

    def test_external_commands_use_current_session_once_and_never_require_gui(self):
        mod=self.load()
        def update(action,**extra):
            request=dict(schema=1,guard=True,login_start=False,exit_when_done=False,count=3,
                         session=mod.session,battle_seq=mod.battle_seq,action=action,
                         at=(self.now-datetime.datetime(1970,1,1)).total_seconds())
            request.update(extra)
            (self.folder/'external-task.json').write_text(json.dumps(request))
            return pulse()
        def pulse():
            self.now+=datetime.timedelta(seconds=2)
            mod.tick()
            return json.loads((self.folder/'auto-task.json').read_bytes())
        self.assertEqual(update('start',session='previous')['run_token'],0)
        self.assertEqual(update('start',at=0)['run_token'],0)
        self.assertEqual(update('start',battle_seq=1)['run_token'],0)
        self.assertEqual(update('start')['run_token'],1)
        receipt=json.loads((self.folder/'auto-task-start.json').read_bytes())
        self.assertEqual(receipt['stage'],'start_requested')
        self.assertFalse(receipt['daemon_recent'])
        self.assertEqual(pulse()['run_token'],1)
        mod.battle_shown()
        self.assertEqual(update('start')['run_token'],1)
        self.assertEqual(update('stop')['halt_token'],1)
        mod.battle_quit()
        final=pulse()
        self.assertEqual((final['control_mode'],final['battle_seq'],final['count']),('external',1,3))
        self.assertFalse(final['in_battle'])
        self.hub.getSingleEntity.assert_not_called()
        self.ui.createUiElement.assert_not_called()

    def test_mod_daemon_roundtrip_and_restart_never_replay_run_token(self):
        from tools import auto_task_daemon as daemon
        with ExitStack() as stack:
            mod=self.load()
            from tests.controls_fixture import table
            mod.read_controls=table
            card=self.folder/'auto-task-daemon.json'
            clock=Mock(return_value=10.)
            stack.enter_context(patch.multiple(daemon, CARD=card, STATUS=self.folder/'status.json',
                                              game_window=Mock(return_value=(123,456))))
            stack.enter_context(patch.object(daemon.time,'monotonic',clock))
            for name,mock in (('bound_game_window',Mock(return_value=True)),
                              ('sole_client',Mock(return_value=True)),('process_start_ns',Mock(return_value=1))):
                stack.enter_context(patch.object(daemon,name,mock,create=True))
            with patch.object(daemon.threading,'Thread'),patch.object(daemon,'OperatorInput'):
                d=daemon.Daemon()
            d.client=(456,1)
            d.note=Mock()
            d.state=lambda *args:json.loads((self.folder/'auto-task.json').read_bytes())
            d.rebind=Mock(return_value=False)
            d.outside_intervention=Mock(return_value=None)
            d.launch=Mock(side_effect=AssertionError('unexpected client input'))
            def pulse(action=None):
                if action:
                    payload=dict(schema=1,count=2,login_start=False,guard=False,exit_when_done=False,
                                 action=action,session=mod.session,battle_seq=mod.battle_seq,
                                 at=(self.now-datetime.datetime(1970,1,1)).total_seconds())
                    (self.folder/'external-task.json').write_text(json.dumps(payload))
                self.now+=datetime.timedelta(seconds=1.1)
                clock.return_value+=1.1
                mod.tick()
                d.publish(*d.step())
                return json.loads(card.read_bytes())
            idle=pulse()
            self.assertEqual((idle['session'],idle['game_pid'],idle['run_token']),(mod.session,456,0))
            self.assertTrue(pulse('start')['pending'])
            self.assertTrue(pulse()['running'])
            self.assertEqual(d.task['count'],2)
            self.assertFalse(pulse('stop')['running'])
            self.assertIsNone(d.task)
            self.assertTrue(pulse('start')['pending'])
            mod=self.load()
            self.assertFalse(pulse()['pending'])
            self.assertFalse(pulse()['running'])
            self.assertIsNone(d.task)
            self.assertTrue(pulse('start')['pending'])
            self.assertFalse(pulse('stop')['pending'])
            self.assertFalse(pulse()['running'])
            d.launch.assert_not_called()
