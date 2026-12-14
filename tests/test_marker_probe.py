"""Probe and input-reader integration with a fake UI and a real bounded file."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest

from tests import test_telemetry_probe as fixture
from tests.test_fast_weapon_probe import Entity, HiddenEntity
from wows_autopilot.marker_feedback import MarkerFeedback


class MarkerProbeTests(unittest.TestCase):
    def load(self, enabled=True, purpose='asymmetric_battle'):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.path=self.root/'marker-live.json'
        config=dict(revision='pilot',enable_projection_queries=True,enable_fast_projection=True,
                    enable_marker_feedback=enabled,
                    capture_limits=dict(id='pilot',purpose=purpose,wall_seconds=60,samples=60))
        (self.root/'fields.json').write_text(json.dumps(config))
        self.mouse=NS(active=False,x=300.,y=175.,overGUI=False)
        self.marker=Entity(21,screenPosition=NS(position=NS(x=300,y=200),extended=False,behindCamera=False))
        self.groups={'stage':[Entity(10,stage=NS(width=1920,height=1080))],
                     'mouse':[Entity(11,mouse=self.mouse)],'selectedMouseHandler':[],
                     'screenPosition':[HiddenEntity(99),self.marker]}
        self.s=fixture.TelemetryProbeTests().load(str(self.root),NS(isBattleStarted=lambda:True),
            NS(getEntityCollections=lambda name:[]),NS(stage='stage',mouse='mouse',screenPosition='screenPosition'))
        self.s['dataHub'].getEntityCollections=self.groups.get
        self.s['battle'].getAllShips=lambda:[NS(uiId=21,isAlive=lambda:True)]
        self.s['marker_tick'](100.)
        return self.s

    def test_single_slot_roundtrip_and_fresh_visible_only(self):
        s=self.load()
        self.assertIsNone(json.loads(self.path.read_bytes())['ui'])
        self.clock=100.
        gate=NS(world=NS(source_session=s['SESSION'],battle_serial=s['BATTLE_SERIAL'][0]),
                frame=dict(components={'global':{'stage':[dict(data=dict(width=1920,height=1080))]}}),
                times=lambda:dict(now_game=self.clock))
        reader=MarkerFeedback(self.path,'pilot',gate,21)
        self.mouse.active=True
        for t in (100.06,100.08,100.10):
            s['marker_tick'](t)
        self.clock=100.115
        self.assertTrue(reader.pending())
        self.groups['selectedMouseHandler']=[self.marker]
        s['marker_tick'](100.12)
        self.clock=100.125
        self.assertFalse(reader.pending())
        self.assertEqual(reader.status,'selected')
        self.mouse.active=False
        s['marker_tick'](100.16)
        final=self.path.read_bytes()
        self.assertIsNone(json.loads(final)['start'])
        self.assertIsNone(json.loads(final)['ui'])
        s['marker_tick'](101.)
        self.assertEqual(final,self.path.read_bytes())
        self.assertEqual(s['MARKER_FEEDBACK'][0]['errors'],0)

    def test_rejected_observations_publish_only_a_bounded_reason(self):
        for reason in ('stage_missing','over_gui','gui_unknown','outside_stage','handler_missing',
                       'handler_ambiguous','positions_unavailable','ships_unavailable',
                       'handler_not_visible','markers_ambiguous'):
            with self.subTest(reason=reason):
                s=self.load()
                gate=NS(world=NS(source_session=s['SESSION'],battle_serial=s['BATTLE_SERIAL'][0]),
                        frame=dict(components={'global':{'stage':[dict(data=dict(width=1920,height=1080))]}}),
                        times=lambda:dict(now_game=100.))
                reader=MarkerFeedback(self.path,'pilot',gate,21)
                self.mouse.active=True
                if reason=='stage_missing':self.groups['stage']=[]
                if reason=='over_gui':self.mouse.overGUI=True
                if reason=='gui_unknown':self.mouse.overGUI=None
                if reason=='outside_stage':self.mouse.x=1920
                if reason=='handler_missing':self.groups['selectedMouseHandler']=None
                if reason=='handler_ambiguous':self.groups['selectedMouseHandler']=[self.marker]*2
                if reason=='positions_unavailable':self.groups['screenPosition']=[]
                if reason=='ships_unavailable':s['battle'].getAllShips=lambda:[]
                if reason=='handler_not_visible':self.groups['selectedMouseHandler']=[NS(id=99221344)]
                if reason=='markers_ambiguous':self.groups['screenPosition']=[self.marker]*4
                s['marker_tick'](100.06)
                data=self.path.read_bytes()
                self.assertEqual(json.loads(data)['ui'],reason)
                self.assertNotIn(b'99221344',data)
                self.assertLess(len(data),2048)
                gate.times=lambda:dict(now_game=100.07)
                self.assertFalse(reader.pending())
                self.assertEqual((reader.status,reader.failure,reader.samples),('unavailable',reason,1))
                self.assertIsNone(reader.retry_reason)
                self.assertEqual(s['MARKER_FEEDBACK'][0]['errors'],0)

    def test_disabled_or_non_formal_does_not_collect(self):
        for enabled,purpose in ((False,'asymmetric_battle'),(True,'field_capture')):
            s=self.load(enabled,purpose)
            self.assertIsNone(s['MARKER_FEEDBACK'][0])
            self.assertFalse(self.path.exists())

    def test_active_cannot_cross_pause_terminal_or_sampling_budget(self):
        for reason in ('pause','terminal','budget','elapsed','capture'):
            s=self.load()
            self.mouse.active=True
            s['marker_tick'](100.06)
            last=self.path.read_bytes()
            if reason=='pause':(self.root/'pause.json').touch()
            if reason=='terminal':s['TERMINAL_STARTED'][0]=1
            if reason=='budget':s['MARKER_FEEDBACK'][0]['seq']=1024
            if reason=='capture':s['CAPTURE_LIMITS'][0]['id']='changed'
            s['marker_tick'](100.5 if reason=='elapsed' else 100.10)
            self.assertEqual(self.path.read_bytes(),last,reason)

    def test_optional_file_failure_disables_only_feedback(self):
        s=self.load()
        self.mouse.active=True
        def fail(*args):
            raise IOError('slot busy')
        s['write_probe_json']=fail
        for t in (101.,102.,103.):
            self.mouse.active=t!=102.
            s['marker_tick'](t)
        self.assertIsNone(s['MARKER_FEEDBACK'][0])
        self.assertTrue(s['ALIVE'][0])
        s['reset_capture_state']()
        self.assertIsNone(s['MARKER_FEEDBACK'][0])
