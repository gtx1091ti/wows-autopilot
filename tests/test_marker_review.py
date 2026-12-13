"""Offline, public-API mocks only."""
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock


class Entity(dict):
    def __init__(self, ident, **data):
        super().__init__(data)
        self.id=ident


class MarkerReviewTests(unittest.TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.summary=self.root/'marker-summary.json'
        self.t=0.
        self.mouse=NS(x=300,y=175,active=False,overGUI=False)
        self.groups={'mouse':[Entity(1,mouse=self.mouse)],
                     'stage':[Entity(1,stage=NS(width=1920,height=1080))],
                     'screenPosition':[], 'selectedMouseHandler':[],'closestMouseHandler':[]}
        self.cc=NS(mouse='mouse',stage='stage',mouseHandler='mouseHandler',screenPosition='screenPosition')
        self.events=Mock(spec=['onBattleShown','onBattleQuit','onBattleEnd'])
        self.callbacks=Mock(spec=['perTick','cancel'])
        self.battle=Mock(spec=['getAllShips'])
        self.battle.getAllShips.return_value=[NS(uiId=5,isAlive=lambda:True),NS(uiId=6,isAlive=lambda:False)]

    def load(self):
        data=runpy.run_path(str(Path(__file__).resolve().parents[1]/'diagnostics/MarkerReview/Main.py'),
            init_globals=dict(long=int,events=self.events,callbacks=self.callbacks,battle=self.battle,
                constants=NS(UiComponents=self.cc),dataHub=NS(getEntityCollections=self.groups.get),
                utils=NS(getModDir=lambda:str(self.root),isFile=lambda p:Path(p).is_file(),
                    jsonEncode=json.dumps,getTimeFromGameStart=lambda:self.t)))
        return data['instance']

    def start(self):
        (self.root/'enabled').touch()
        a=self.load()
        a.enter()
        a.enter()
        self.callbacks.perTick.assert_called_once()
        return a

    def test_disabled_or_existing_receipt_does_not_subscribe(self):
        self.load()
        self.assertFalse(self.summary.exists())
        (self.root/'enabled').touch()
        self.summary.write_text('previous')
        self.load()
        self.assertEqual(self.summary.read_text(),'previous')
        self.events.onBattleShown.assert_not_called()

    def test_only_relative_marker_observations_of_visible_live_ships(self):
        a=self.start()
        for ident in (5,6,7):
            ship=Entity(ident,mouseHandler=NS(markerSize=32,isCentered=False),
                       screenPosition=NS(position=NS(x=300,y=200),extended=False,behindCamera=False))
            self.groups['screenPosition'].append(ship)
            self.groups['selectedMouseHandler'].append(ship)
        a.tick()
        self.battle.getAllShips.assert_not_called()
        self.mouse.active=True
        self.t=.05
        a.tick()
        self.t=.6
        a.tick()
        self.battle.getAllShips.assert_called_once()
        self.mouse.active=False
        self.t=.7
        a.tick()
        self.assertEqual(json.loads(self.summary.read_bytes())['state'],'ready')
        a.finish()
        a.enter()
        a.finish()
        self.callbacks.cancel.assert_called_once()
        self.callbacks.perTick.assert_called_once()
        report=json.loads(self.summary.read_bytes())
        self.assertEqual(report['state'],'finished')
        self.assertEqual(len(report['rows']),2)
        ui=report['rows'][0]['ui']
        self.assertEqual(ui['selectedMouseHandler'],[5])
        self.assertEqual(ui['closestMouseHandler'],[])
        self.assertIsNone(ui['lookMouseHandler'])
        self.assertEqual(ui['nearest'],[dict(id=5,dx=0,dy=-25,radius=32,centered=False)])
        self.assertNotIn('300',json.dumps(report['rows']))

    def test_ambiguous_mouse_is_unavailable_not_idle(self):
        a=self.start()
        self.groups['mouse']*=2
        a.tick()
        self.assertEqual(a.counters['unavailable'],1)
        self.assertEqual(a.counters['idle'],0)
        self.battle.getAllShips.assert_not_called()
        self.t=1801.
        a.tick()
        self.assertFalse(a.active)

    def test_bounded_buffer_and_no_unbounded_active_loop(self):
        a=self.start()
        for i in range(900):
            self.t=i*.02
            self.mouse.active=bool(i%2)
            a.tick()
        self.assertFalse(a.active)
        self.assertEqual(len(json.loads(self.summary.read_bytes())['rows']),768)

    def test_failures_stop_after_five_and_never_record_exception_content(self):
        a=self.start()
        self.mouse.active=True
        self.battle.getAllShips.side_effect=ValueError('sensitive')
        for i in range(10):
            self.t=float(i)
            a.tick()
            self.mouse.active=False
            self.t+=.5
            a.tick()
            self.mouse.active=True
        self.assertNotIn('sensitive',self.summary.read_text())
        self.assertEqual(a.counters['errors'],5)
        self.assertFalse(a.active)
