"""Regression for the 1.0.19 pre-press rejection and permanently armed capture."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from tests.test_windows_input import Clock, FakeBackend
from tools.cancel_unstarted_asymmetric import cancel
from tools.queue_asymmetric_port import process_port, reserve_queue_press
from wows_autopilot.windows_input import MenuInput


class PortPressTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.capture='asymmetric-battle-incident'
        self.probe=self.root/'probe'
        self.folder=self.root/'evidence/telemetry/trials'/self.capture
        self.receipt=self.folder/'port-queue-attempt.json'
        self.folder.mkdir(parents=True)
        self.probe.mkdir()
        (self.root/'output').mkdir()
        for p,data in [(self.root/'output/asymmetric-battle-staged-plan.json',dict(capture_id=self.capture)),
                       (self.probe/'fields.json',dict(capture_limits=dict(id=self.capture))),
                       (self.probe/'paused-status.json',dict(state='paused',sampling_active=False)),
                       (self.probe/'capture-used.json',dict(id='previous'))]:
            p.write_text(json.dumps(data),encoding='utf8')
        self.clock=Clock()
        self.backend=FakeBackend()
        self.backend.menu_cursor_matches=lambda pos:True
        self.io=MenuInput(self.backend,clock=lambda:self.clock.now,sleep=self.clock.sleep)

    def queue(self,check=lambda:None):
        with patch('tools.queue_asymmetric_port.time.sleep'):
            process_port(self.capture,self.receipt,self.io,self.backend,check,lambda:('queue',(960,30)))

    def test_the_reported_failure_never_leaves_an_attempt_and_cancels_normally(self):
        self.backend.menu_cursor_matches=lambda pos:self.clock.now<.1
        with self.assertRaisesRegex(RuntimeError,'moved before press; no press issued'):
            self.queue()
        self.assertLess(self.clock.now,.28)
        self.assertEqual(self.backend.events,[('move_absolute',960,30)])
        self.assertFalse(self.receipt.exists())
        cancelled=cancel(self.capture,self.root,self.probe)
        self.assertEqual(cancelled['native_inputs'],0)
        self.assertEqual(json.loads((self.probe/'pause.json').read_bytes())['capture_id'],self.capture)

    def test_transient_hover_drift_stabilizes_without_a_second_move_or_click(self):
        self.backend.menu_cursor_matches=lambda pos:not (.1<=self.clock.now<.16)
        send=self.backend.send
        def traced(event,*args):
            if event=='move_absolute':self.assertFalse(self.receipt.exists())
            if event=='mouse_down':
                self.assertGreaterEqual(self.clock.now,.18)
                self.assertEqual(json.loads(self.receipt.read_bytes())['state'],'reserved')
            send(event,*args)
        self.backend.send=traced
        self.queue()
        self.assertEqual(self.backend.events,[('move_absolute',960,30),('mouse_down','left'),('mouse_up','left')])
        with self.assertRaises(FileExistsError):self.queue()
        self.assertEqual(len(self.backend.events),3)

    def test_drift_while_writing_reservation_revokes_only_before_send(self):
        self.backend.menu_cursor_matches=lambda pos:not self.receipt.exists()
        with self.assertRaisesRegex(RuntimeError,'no press issued'):self.queue()
        self.assertEqual(self.backend.events,[('move_absolute',960,30)])
        self.assertFalse(self.receipt.exists())

    def test_final_dock_guard_changing_while_reserving_never_presses(self):
        def changed():
            if self.receipt.exists():raise RuntimeError('route changed')
        with self.assertRaisesRegex(RuntimeError,'route changed'):self.queue(changed)
        self.assertEqual(self.backend.events,[('move_absolute',960,30)])
        self.assertFalse(self.receipt.exists())

    def test_replaced_receipt_is_not_revoked(self):
        undo=reserve_queue_press(self.receipt,dict(capture_id=self.capture,state='reserved'))
        self.receipt.write_bytes(b'{"capture_id":"other"}')
        with self.assertRaisesRegex(RuntimeError,'changed'):undo()
        self.assertEqual(json.loads(self.receipt.read_bytes())['capture_id'],'other')

    def test_uncertain_mouse_down_or_release_keeps_capture_blocked(self):
        for fail in ['mouse_down','mouse_up']:
            with self.subTest(fail=fail):
                self.backend.fail_event=fail
                with self.assertRaises(RuntimeError):self.queue()
                self.assertTrue(self.receipt.exists())
                with self.assertRaises(ValueError):cancel(self.capture,self.root,self.probe)
                self.assertFalse((self.probe/'pause.json').exists())
                self.assertEqual(sum(e[0]=='mouse_down' for e in self.backend.events),1)
                self.receipt.unlink()
                self.backend.events.clear()
                self.io=MenuInput(self.backend,clock=lambda:self.clock.now,sleep=self.clock.sleep)
