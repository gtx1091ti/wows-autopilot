"""Exercise the viewport handoff with a recording Windows backend, never native input."""
from concurrent.futures import Future
from dataclasses import replace
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

from tests import test_viewport_contract as windows
from tests import test_combat_runtime as live
from wows_autopilot.combat_runtime import CombatRuntime
from wows_autopilot.viewport_contract import ViewportRefresh
from wows_autopilot.windows_input import BoundedInput, InputFocusUnavailable, ViewportChanged


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.backend,self.os=windows.PhysicalWindowCoordinateTests().backend()
        self.backend.watch_viewport=True
        self.backend.viewport_dirty=False
        self.previous=self.backend.binding
        self.raw=BoundedInput(self.backend)
        self.tracker=ViewportRefresh(self.previous,'id')
        self.assertEqual(self.observe(10),'current')

    def observe(self,n,*,size=None,k=1,age=0,clock=None,binding=None,session='s'):
        w,h=size or self.os.size
        frame=windows.ViewportContractTests().frame(w/k,h/k,k)
        frame.update(sequence=n,game_clock=clock if clock is not None else float(n),
                     session=session,probe_sampling={'capture_limits':{'id':'id'}})
        return self.tracker.observe(frame,binding or self.previous,changed=self.backend.viewport_dirty,age=age)

    def proposal(self):
        with self.assertRaises(ViewportChanged) as caught:
            self.raw.check()
        self.assertFalse(self.raw.cancel.is_set())
        self.assertTrue(self.backend.viewport_dirty)
        return caught.exception.candidate

    def test_size_and_dpi_wait_for_hud_and_recheck_window_before_commit(self):
        self.os.size=(2880,1800)
        self.os.dpi=192
        b=self.proposal()
        for n,size in [(10,None),(11,(1920,1080)),(12,None),(12,None),(14,None)]:
            self.assertEqual(self.observe(n,size=size,binding=b),'hold')
        with self.assertRaises(RuntimeError):self.tracker.commit()
        self.assertEqual(self.observe(15,binding=b),'ready')
        self.os.dpi=144
        self.assertFalse(self.raw.confirm_viewport(b))
        self.assertEqual(self.backend.binding,self.previous)
        self.tracker.reset_candidate()
        new=self.proposal()
        self.assertEqual(self.observe(16,binding=new),'hold')
        self.assertEqual(self.observe(17,binding=new),'ready')
        self.assertTrue(self.raw.confirm_viewport(new))
        self.tracker.commit()
        self.raw.check()
        self.assertFalse(self.backend.viewport_dirty)
        self.assertEqual(self.os.events,[])
        self.assertEqual(self.backend.binding,new)
        self.assertEqual(self.tracker.generation,1)

    def test_cache_never_overrides_repeated_sequence_with_inconsistent_geometry(self):
        self.assertEqual(self.observe(11),'current')
        self.assertEqual(self.observe(11,k=1.25),'hold')
        self.assertEqual(self.observe(11),'hold')
        self.assertEqual(self.observe(12),'hold')
        self.assertEqual(self.observe(13),'ready')
        self.tracker.commit()
        self.assertEqual(self.observe(14),'current')
        self.assertEqual(self.observe(13),'hold')

    def test_ui_scale_only_discards_stale_or_repeated_frames(self):
        for n,age,clock in [(11,0,1),(12,.8,2),(13,0,3),(14,0,3),(15,-.2,4),(16,0,5)]:
            self.assertEqual(self.observe(n,k=1.5,age=age,clock=clock),'hold')
        self.assertEqual(self.observe(17,k=1.5,clock=6),'ready')
        self.assertTrue(self.raw.confirm_viewport(self.previous))
        self.tracker.commit()
        self.assertEqual(self.observe(18,k=1.5),'current')
        with self.assertRaisesRegex(ValueError,'battle changed'):self.observe(19,k=1.5,session='new')
        with self.assertRaisesRegex(ValueError,'owner changed'):
            self.observe(19,binding=replace(self.previous,pid=888))

    def test_race_with_stop_or_focus_never_authorizes_input(self):
        self.os.size=(1600,900)
        new=self.proposal()
        self.os.focus=999
        with self.assertRaises(InputFocusUnavailable):self.raw.confirm_viewport(new)
        self.os.focus=123
        self.backend.user.GetAsyncKeyState=lambda k:0x8000 if k==0x7b else 0
        with self.assertRaisesRegex(RuntimeError,'F12'):self.raw.check()
        self.assertTrue(self.raw.cancel.is_set())
        with self.assertRaises(RuntimeError):self.raw.confirm_viewport(new)
        self.assertEqual(self.os.events,[])
        self.assertEqual(self.backend.binding,self.previous)

    def test_rapid_restore_still_requires_two_frames(self):
        self.os.size=(800,600)
        self.proposal()
        self.os.size=(1920,1080)
        self.assertEqual(self.proposal(),self.previous)
        self.assertEqual(self.observe(11),'hold')
        self.assertEqual(self.observe(12),'ready')

    def test_older_frames_cannot_complete_a_pending_change(self):
        self.assertEqual(self.observe(20,k=1.25),'hold')
        self.assertEqual(self.observe(11,k=1.25),'hold')
        self.assertEqual(self.observe(12,k=1.25),'hold')
        self.assertEqual(self.observe(21,k=1.25),'hold')
        self.assertEqual(self.observe(22,k=1.25),'ready')
        self.assertEqual(self.observe(22,k=1.25,clock=21.8),'hold')

    def test_new_dimensions_during_a_move_drop_the_pending_click(self):
        # Simulate Windows changing scale after the cursor moved, before the press.
        def send(event,*args):
            self.os.events.append(event)
            if event=='move_absolute':self.os.dpi=192
        self.backend.send=send
        with self.assertRaises(ViewportChanged):
            self.raw.click((100,50))
        self.assertEqual(self.os.events,['move_absolute'])
        self.assertEqual(self.raw.held,[])
        self.assertFalse(self.raw.cancel.is_set())

    def test_discard_stale_projection_and_job_without_resetting_user_handoff(self):
        controller=live.Controller()
        controller.binding=self.previous
        acquisition=live.Acquisition()
        io=live.Input()
        runtime=CombatRuntime(controller,acquisition,'id',lambda _:None,lambda _:None)
        self.addCleanup(runtime.close,io)
        runtime.decision={'stale':True}
        runtime.target_context=('s',1,7)
        runtime.exchange.pending={'old':True}
        runtime._scope_response_signature=('old',)
        runtime.input_handoff={'reason':'observing_camera'}
        runtime.training_gate=Mock(secondary_binding=self.previous)
        controller.decision_provider=NS(cached='old')
        job=runtime.worker.future=Future()
        runtime.invalidate_viewport(io)
        self.assertTrue(io.released)
        self.assertIsNone(runtime.exchange.pending)
        self.assertIsNone(runtime._scope_response_signature)
        self.assertFalse(runtime.drain_viewport_worker())
        with self.assertRaises(RuntimeError):runtime.accept_viewport(self.previous,16)
        job.set_result(dict(stale=True))
        self.assertTrue(runtime.drain_viewport_worker())
        self.assertEqual(runtime.viewport_discarded_jobs,1)
        self.assertEqual(runtime.discarded_decisions,0)
        self.assertTrue(runtime.drain_viewport_worker())
        self.assertEqual(runtime.viewport_discarded_jobs,1)
        rebound=replace(self.previous,width=1280,height=720)
        runtime.accept_viewport(rebound,16)
        self.assertIsNone(runtime.training_gate.secondary_binding)
        self.assertEqual(controller.binding,rebound)
        self.assertIsNone(controller.decision_provider.cached)
        self.assertEqual(runtime._discard_through_sequence,15)
        self.assertIsNone(runtime.decision)
        self.assertEqual(runtime.input_handoff,{'reason':'observing_camera'})
        self.assertEqual(controller.executed_threads,[])
