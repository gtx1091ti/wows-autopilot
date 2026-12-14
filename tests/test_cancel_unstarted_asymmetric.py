"""Preflight cancellation must never erase a staged or consumed battle journal."""
import json,tempfile,unittest
from pathlib import Path
from tools.cancel_unstarted_asymmetric import cancel
from wows_autopilot.battle_status import publish_status, publish_waiting
class CancelTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.source=self.root/'probe';self.source.mkdir()
        self.id='asymmetric-battle-test';self.folder=self.root/'evidence/telemetry/trials'/self.id
        self.folder.mkdir(parents=True);(self.root/'output').mkdir()
        self.write(self.root/'output/asymmetric-battle-staged-plan.json',{'capture_id':self.id})
        self.write(self.source/'fields.json',{'capture_limits':{'id':self.id}})
        self.write(self.source/'paused-status.json',{'state':'paused','sampling_active':False})
        self.write(self.source/'capture-used.json',{'id':'previous'})
    def write(self,path,v):path.write_text(json.dumps(v),encoding='utf8')
    def test_acknowledged_unused_capture_can_be_cancelled_twice(self):
        record=cancel(self.id,self.root,self.source)
        self.assertEqual(cancel(self.id,self.root,self.source),record)
        self.assertEqual(json.loads((self.source/'pause.json').read_bytes())['capture_id'],self.id)
    def test_started_capture_is_preserved(self):
        self.write(self.source/'capture-used.json',{'id':self.id})
        with self.assertRaises(ValueError):cancel(self.id,self.root,self.source)
        self.assertFalse((self.folder/'preflight-cancelled.json').exists())

    def test_stage_change_removes_old_map_and_counts_until_the_first_bound_frame(self):
        path=self.root/'output/live-battle-status.json'
        publish_status(path,dict(state='ended',capture_id='prior',source_frame=641,
                                 sandbox={'ships':[1]},decision_totals={'accepted':625}))
        publish_waiting(path,self.id)
        waiting=json.loads(path.read_bytes())
        self.assertEqual(waiting['state'],'waiting')
        self.assertEqual(waiting['capture_id'],self.id)
        self.assertTrue(waiting['display_only'])
        for key in ('source_frame','sandbox','decision_totals','operations','input_handoff'):
            self.assertNotIn(key,waiting)
        self.assertFalse(path.with_suffix('.pending').exists())
        cancel(self.id,self.root,self.source)
        self.assertEqual(json.loads(path.read_bytes())['completion'],'cancelled_before_start')

    def test_cancellation_cannot_overwrite_running_or_other_display(self):
        path=self.root/'output/live-battle-status.json'
        for status in (dict(state='waiting',capture_id='different'),
                       dict(state='running',capture_id=self.id,source_frame=1)):
            publish_status(path,status)
            cancel(self.id,self.root,self.source)
            self.assertEqual(json.loads(path.read_bytes()),status)

    def test_waiting_display_failure_is_nonfatal(self):
        publish_waiting(self.root/'absent/live-battle-status.json',self.id)
        self.assertFalse((self.root/'absent').exists())
        self.assertFalse((self.source/'pause.json').exists())

    def test_first_load_receipt_must_match_both_session_and_source(self):
        self.write(self.root/'output/asymmetric-battle-staged-plan.json',dict(capture_id=self.id,source_sha256='hash'))
        self.write(self.source/'fields.json',dict(capture_limits=dict(id=self.id),
            arm_next_battle=dict(capture_id=self.id,previous_session='s',previous_capture_id=None)))
        status=dict(state='paused',session='s',sampling_callback_registered=False,
            event_rearm_protocol=1,loaded_source_sha256='hash')
        for override in (dict(session='different'),dict(loaded_source_sha256='other'),dict(sampling_active=True)):
            self.write(self.source/'paused-status.json',dict(status,**override))
            with self.assertRaises(ValueError):cancel(self.id,self.root,self.source)
        self.write(self.source/'paused-status.json',status)
        self.assertEqual(cancel(self.id,self.root,self.source)['native_inputs'],0)

    def test_never_cancel_reserved_click(self):
        self.write(self.folder/'port-queue-attempt.json',dict(state='reserved'))
        with self.assertRaises(ValueError):cancel(self.id,self.root,self.source)
