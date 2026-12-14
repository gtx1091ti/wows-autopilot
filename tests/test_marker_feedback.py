import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from wows_autopilot.marker_feedback import MarkerFeedback
from tests import test_secondary_training_execution as fixtures


class MarkerFeedbackTests(unittest.TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/'live.json'
        self.f=fixtures.SecondaryTrainingExecutionTests().fixture()
        self.run='7'*32
        self.idle=dict(schema=1,run=self.run,seq=1,ui=None,session=self.f.world.source_session,
                       battle_serial=self.f.world.battle_serial)
        self.path.write_text(json.dumps(self.idle))
        self.ui=dict(geometry='observed',stage=[1920,1080],over_gui=False,
                     selectedMouseHandler=[],nearest=[dict(id=21,dx=.1,dy=-25.2)])
        self.packet=dict(self.idle,seq=2,t=100.11,start=100.01,ui=self.ui)

    def test_only_current_activation_same_marker_and_stage_can_defer_release(self):
        reader=MarkerFeedback(self.path,self.run,self.f.gate,21)
        self.assertEqual(reader.evaluate(self.packet,100.115),'pending')
        for fields in (dict(seq=1),dict(session='old'),dict(battle_serial=10),dict(start=100.02),dict(t=100.04),dict(t=100.2),
                       dict(start=99),dict(ui=None)):
            self.assertNotEqual(reader.evaluate(dict(self.packet,**fields),100.115),'pending')
        for change in (dict(over_gui=True),dict(stage=[1440,900]),dict(nearest=[]),
                       dict(nearest=[dict(id=21,dx=13,dy=-25)]),dict(selectedMouseHandler=[22]),
                       dict(selectedMouseHandler=None),dict(selectedMouseHandler=[21,22])):
            packet=dict(self.packet,ui=dict(self.ui,**change))
            self.assertNotEqual(reader.evaluate(packet,100.115),'pending')

    def test_partial_stale_wrong_run_and_preexisting_active_data_do_not_extend(self):
        for text in ('{',' '*2049,json.dumps(dict(self.packet,run='b'*32)),json.dumps(self.packet)):
            self.path.write_text(text)
            reader=MarkerFeedback(self.path,self.run,self.f.gate,21)
            self.assertFalse(reader.pending())
            self.path.write_text(json.dumps(self.packet))
            self.assertEqual(reader.evaluate(self.packet,100.115),'unavailable')

    def execute(self,ready,stop=False):
        f=self.f
        start=f.clock.now
        f.raw.marker_feedback_factory=lambda gate,target:MarkerFeedback(self.path,self.run,gate,target)
        def update():
            elapsed=f.clock.now-start
            if stop and elapsed>=.14:
                f.raw.stop()
                return
            ui=dict(self.ui,selectedMouseHandler=[21] if elapsed>=ready else [])
            packet=dict(self.packet,t=100.+elapsed,ui=ui)
            self.path.write_text(json.dumps(packet))
        f.clock.callback=update
        fixtures.SecondaryTrainingExecutionTests().authorize(f)
        f.io.click(f.action['point'],ctrl=True)
        self.assertEqual(f.backend.events,[('key_down','ctrl'),('move_absolute',2000,950),
            ('mouse_down','left'),('mouse_up','left'),('key_up','ctrl')])
        event=f.gate.input_events[-1]
        self.assertEqual(event['requested_hold_ms'],40.)
        self.assertAlmostEqual(event['screen_age_ms'],75.)
        self.assertNotIn('confirmed',event)
        return event

    def test_selected_before_normal_release_has_no_delay(self):
        event=self.execute(.1)
        self.assertEqual((event['hold_ms'],event['hover_state']),(40,'selected'))

    def test_late_hover_releases_before_hard_limit(self):
        event=self.execute(.155)
        self.assertEqual(event['hover_state'],'selected')
        self.assertTrue(80<=event['hold_ms']<88)

    def test_pending_has_a_hard_limit(self):
        event=self.execute(.5)
        self.assertEqual((event['hold_ms'],event['hover_state']),(145,'pending'))

    def test_stop_during_extension_releases_immediately(self):
        with self.assertRaisesRegex(RuntimeError,'input stopped'):
            self.execute(.5,stop=True)
        self.assertEqual(self.f.raw.held,[])
        self.assertEqual(self.f.backend.events[-2:],[('mouse_up','left'),('key_up','ctrl')])
