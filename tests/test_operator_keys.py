"""No game launch or real key input. Exercise both ends of the settings bridge."""
import datetime
import json
import os
from pathlib import Path
import re
import runpy
import sys
import shutil
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import solver
from wows_autopilot.key_settings import CONFIG, MODAL, ROWS, catalogue, resources, settings_files
from wows_autopilot.operator_control import OperatorControl, _Art, SLOT_SIZE
from wows_autopilot.operator_keys import Binding, KEYS, cap, valid_vk
from wows_autopilot.operator_presence import TaskStopKeys
from wows_autopilot.windows_input import KEYS as AUTOMATION


class KeyBridgeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.state = self.folder/'auto-task.json'
        self.prefs = {}
        self.engine = NS(KEY_INSERT=210, KEY_HOME=199, KEY_END=207, KEY_DELETE=211,
                         KEY_ESCAPE=1, KEY_F12=88, KEY_W=17, KEY_J=36)
        self.components = {}
        self.now = 5.
        self.down = set()
        self.mappings = []
        self.user = NS(GetAsyncKeyState=lambda k: -32768 if k in self.down else 0,
                       GetForegroundWindow=lambda: 42)
        (self.folder/'operator-keys.json').write_bytes(catalogue(b'<root/>'))

    def load(self, external=False):
        if external:
            (self.folder/'control-mode.json').write_text('{"schema":1,"mode":"external"}')
        utils = NS(getModDir=lambda:str(self.folder), isFile=lambda p:Path(p).is_file(),
                   jsonEncode=json.dumps, jsonDecode=json.loads,
                   timeNowUTC=datetime.datetime.now, getTimeFromGameStart=lambda:self.now)
        ui = NS(getUserPrefs=lambda _,key,d:self.prefs.get(key,d),
                createUiElement=lambda:len(self.components)+1,
                hasComponent=lambda e,c:e in self.components,
                addDataComponentWithId=lambda e,k,d:self.components.update({e:(k,d)}),
                updateUiElementData=lambda e,d:self.components.update({e:(self.components[e][0],d)}))
        events = NS(onKeyEvent=lambda fn:setattr(self,'press',fn),
                    onUserPrefsChanged=lambda fn:setattr(self,'changed',fn))
        cc = NS(userPrefs='prefs',mods_DataComponent='data',commandMappingKey='mapping')
        hub = NS(getSingleEntity=lambda _: {'prefs':NS(userPrefs={'chatBoxWidth':self.prefs})},
                 getEntityCollections=lambda _:self.mappings)
        with patch.dict(sys.modules, Keys=self.engine):
            self.mod = runpy.run_path(str(solver.ROOT/'sandbox/AutoTask/Main.py'),
                init_globals=dict(utils=utils,ui=ui,dataHub=hub,events=events,constants=NS(UiComponents=cc),
                                  callbacks=NS(perTick=lambda cb:1)))['instance']
        self.assertIsNone(self.mod.error)

    def test_duplicate_battle_shown_on_spectator_reconnect_preserves_port_serial(self):
        self.load(external=True)
        def check(seq, active):
            state=json.loads(self.state.read_bytes())
            self.assertEqual((state['battle_seq'],state['in_battle']),(seq,active))
        self.mod.battle_shown()
        self.mod.battle_shown()
        check(1,True)
        self.mod.battle_end()
        self.mod.battle_shown()   # real next battle without an intermediate quit
        check(2,True)
        self.mod.battle_shown()
        self.mod.battle_end()
        self.mod.battle_quit()
        self.mod.battle_quit()
        check(2,False)
        self.mod.battle_shown()
        check(3,True)

    def edit(self, token):
        self.prefs['gtxap_edit'] = token
        self.changed()

    def key(self, code, ctrl=False):
        self.press(NS(key=code,isKeyDown=lambda:True,isKeyUp=lambda:False,isShiftDown=lambda:False,
                      isCtrlDown=lambda:ctrl,isAltDown=lambda:False))
        self.assertIsNone(self.mod.error)

    def apply(self):
        self.prefs['gtxap_key'] = self.mod.binding_data['draft']
        self.changed()

    def test_only_changing_the_ship_updates_the_heartbeat_immediately(self):
        self.load()
        previous=json.loads(self.state.read_bytes())
        for ship in (1,2,0):
            self.prefs['gtxap_ship']=ship
            self.changed()
            current=json.loads(self.state.read_bytes())
            self.assertEqual(current['ship_choice'],ship)
            self.assertGreater(current['seq'],previous['seq'])
            self.assertEqual(current['run_token'],previous['run_token'])
            previous=current

    def test_unconfigured_default_is_insert_in_both_modes(self):
        for external in (False,True):
            self.load(external)
            self.assertEqual(self.mod.binding_data['label'],'INS')
            self.assertEqual(json.loads(self.state.read_bytes())['toggle_vk'],0x2D)
            self.assertEqual(TaskStopKeys(self.state).key_name,'Insert')
            self.assertEqual(OperatorControl(42,user=self.user,binding_path=self.state).receipt()['toggle_key'],'Insert')

    def test_apply_to_live_hud_queue_port_and_reload(self):
        self.load()
        battle = OperatorControl(42,user=self.user,show_badge=False,binding_path=self.state,clock=lambda:self.now)
        self.edit(1)
        self.key(self.engine.KEY_HOME)
        self.assertEqual(self.mod.binding_data['label'],'HOME')
        self.assertEqual(json.loads(self.state.read_bytes())['toggle_vk'],45)
        self.apply()
        self.edit(0)
        self.mod.publish()
        self.assertEqual(self.mod.published['toggleKey'],'Home')
        self.now += 1
        self.down = {36}  # still held during apply
        self.assertFalse(battle.poll_hotkey())
        self.assertEqual(battle.receipt()['toggle_key'],'Home')
        self.down = {45}
        self.assertFalse(battle.poll_hotkey())
        self.down = {36}
        self.assertTrue(battle.poll_hotkey())
        self.assertFalse(battle.poll_hotkey())
        self.assertEqual(battle.receipt()['toggles'][0]['toggle_key'],'Home')
        self.load(external=True)
        keys = TaskStopKeys(self.state)
        keys.poll(self.user,True,lambda:True)
        self.assertEqual(keys.consume(),'Home')
        self.down.clear()
        keys.poll(self.user,True,lambda:False)
        self.down.add(36)
        keys.poll(self.user,True,lambda:False)
        self.assertEqual(keys.consume(),'battle_toggle')

    def test_cancel_reset_timeout_and_stale_token(self):
        self.prefs.update(gtxap_edit=1,gtxap_key=36)
        self.load(external=True)
        self.key(self.engine.KEY_END)
        self.assertEqual(self.mod.draft,36)
        self.edit(2)
        self.key(self.engine.KEY_END)
        self.assertEqual(self.mod.draft,35)
        self.edit(0)
        self.assertEqual(self.mod.draft,36)
        self.edit(3)
        self.key(self.engine.KEY_ESCAPE)
        self.assertEqual(self.mod.draft,36)
        self.edit(4)
        self.now += 11
        self.mod.tick()
        self.key(self.engine.KEY_END)
        self.assertFalse(json.loads(self.state.read_bytes())['key_capture'])
        self.assertEqual(self.mod.draft,36)
        self.edit(5)
        self.key(self.engine.KEY_DELETE)
        self.apply()
        self.assertEqual(self.mod.saved,45)

    def test_conflicts_replay_and_emergency(self):
        self.load()
        self.mappings = [{'mapping':NS(keyId=199,context='alive',mods=0)}]
        for token, code in enumerate((199,88,17,207),1):
            self.edit(token)
            self.key(code,ctrl=code==207)
            self.assertTrue(self.mod.binding_data['error'])
            self.assertEqual(self.mod.draft,45)
        self.mappings[0]['mapping'].context='replay'
        self.edit(5)
        self.key(199)
        self.assertEqual(self.mod.draft,36)
        self.edit(6)
        self.down = {45}
        stop = TaskStopKeys(self.state)
        stop.poll(self.user,True,lambda:True)
        self.assertIsNone(stop.consume())
        self.down.add(123)
        stop.poll(self.user,True,lambda:True)
        self.assertEqual(stop.consume(),'F12')

    def test_assigning_current_key_does_not_trigger_takeover(self):
        self.load()
        b = Binding(self.state,clock=lambda:self.now)
        self.edit(1)
        self.key(self.engine.KEY_INSERT)
        self.down = {45}
        self.assertFalse(b.pressed(self.user))
        self.press(NS(key=self.engine.KEY_INSERT,isKeyDown=lambda:False,isKeyUp=lambda:True))
        self.assertFalse(json.loads(self.state.read_bytes())['key_capture'])
        self.down.clear()
        self.now += .2
        self.assertFalse(b.pressed(self.user))
        self.down.add(45)
        self.assertTrue(b.pressed(self.user))

    def test_torn_status_and_invalid_stored_value(self):
        self.prefs['gtxap_key']=36
        self.load()
        b = Binding(self.state,clock=lambda:self.now)
        self.state.write_bytes(b'{"schema":')
        self.now += 1
        b.refresh()
        self.assertEqual(b.vk,36)
        for invalid in [True, None, '36', 0x7b, 0x1b, 0xffff]:
            self.assertEqual(valid_vk(invalid),45)

    def test_keycaps_fit_and_no_injected_keys(self):
        self.assertFalse(set(KEYS).intersection(AUTOMATION.values()))
        art = _Art()
        for vk in KEYS:
            art.set_key(vk)
            self.assertLessEqual(art.hotkey.width, SLOT_SIZE,cap(vk))


class InstalledKeyRowTests(unittest.TestCase):
    def test_game_build_offline(self):
        build = Path(os.getenv('WOWS_SETTINGS_GAME','D:/Games/World_of_Warships'))/'bin'/solver.BUILD
        if not (build/'idx/gui.idx').exists():
            self.skipTest('local game UI not present')
        ui = resources(build,'gui',{MODAL,ROWS})
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)/'bin'/solver.BUILD/'res_mods'
            base.mkdir(parents=True)
            # Use a private fake game layout. No writes under the installed client.
            def source(_, pkg, wanted):
                return resources(build,pkg,wanted)
            (base.parent/'idx').mkdir()
            (base.parent/'idx/gui.idx').touch()
            for mod in ('AutoTask','PortObserver','TelemetryProbe'):
                shutil.copytree(solver.ROOT/'sandbox'/mod, Path(tmp)/'sandbox'/mod)
            with patch('wows_autopilot.key_settings.resources',source), patch.object(solver,'ROOT',Path(tmp)):
                for mode in ['internal','external','internal']:
                    solver.install_mod_files(base,control_mode=mode)
                    text = (base/MODAL).read_text(encoding='utf8')
                    self.assertEqual(text.count("type: 'AutoTaskKeyRow'"),1)
                    self.assertEqual(text.count('(def element AutoTaskKeyRow '),1)
                    self.assertIn('HotkeyBackground',text)
                    self.assertIn('ready_to_set.png',text)
                    self.assertIn("subName:'gtxap_key'",text)
                    self.assertEqual(re.findall(r'commandId: Cmd\.\w+',text),
                                     re.findall(r'commandId: Cmd\.\w+',ui[MODAL].decode()))
                    stripped = re.sub(r'"[^"]*"','',text)
                    self.assertEqual(stripped.count('('),stripped.count(')'))
                    catalog = json.loads((base/CONFIG).read_bytes())
                    self.assertFalse(catalog['45'][3])
                    self.assertTrue(catalog['112'][3])
                (base/MODAL).write_bytes(b'foreign')
                with self.assertRaises(ValueError):
                    settings_files(base)
                self.assertEqual((base/MODAL).read_bytes(),b'foreign')
