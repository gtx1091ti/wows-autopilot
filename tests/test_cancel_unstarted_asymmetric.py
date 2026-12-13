"""Preflight cancellation must never erase a staged or consumed battle journal."""
import json,tempfile,unittest
from pathlib import Path
from tools.cancel_unstarted_asymmetric import cancel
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
