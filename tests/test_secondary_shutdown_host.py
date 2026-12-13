import io
from contextlib import ExitStack
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import test_director_recovery_host as host_fixtures
from tools import run_director_training as host
from wows_autopilot.world_state import WorldBuilder


class SecondaryShutdownHostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        host_fixtures.DirectorRecoveryHostTests.setUpClass()

    def exercise(self,*,missing=False,cancelled=False):
        fixture=host_fixtures.DirectorRecoveryHostTests()
        f=fixture.fixture()
        f.plan.update(secondary_shutdown_authorized=True,secondary_shutdown_seconds=10)
        if cancelled:f.raw.stop()
        def read(_):
            index=int((f.clock.now-50.)/.5+1e-6)
            frame=fixture.frame(f,index)
            if not missing:
                frame['components']['global']['shipATBA']=[{'entity_id':frame['own_ship']['uiId'],
                    'data':{'enabled':index==0}}]
            return frame
        builder=WorldBuilder()
        emitted=[];frames=io.StringIO();seen=set()
        with tempfile.TemporaryDirectory() as tmp,ExitStack() as stack:
            stack.enter_context(patch.object(host,'SOURCE',Path(tmp)))
            stack.enter_context(patch.object(host,'read',side_effect=read))
            stack.enter_context(patch.object(host,'datetime',f.date))
            stack.enter_context(patch.object(host.time,'monotonic',side_effect=lambda:f.clock.now))
            stack.enter_context(patch.object(host.time,'sleep',side_effect=f.clock.sleep))
            stack.enter_context(patch.object(host,'WorldBuilder',return_value=NS(
                build=lambda frame:builder.build(frame,f.date.now(host.timezone.utc)))))
            status,frame=host.shutdown_secondary(f.raw,f.capture,f.context,f.plan,emitted.append,frames,seen)
        return f,status,frame,emitted,seen

    def test_one_disable_pulse_and_two_new_false_frames_are_archived(self):
        f,status,frame,events,seen=self.exercise()
        self.assertTrue(status['disabled_observed'],status)
        self.assertEqual(status['reserved_key_inputs'],1)
        self.assertEqual(len(status['disabled_evidence']),2)
        self.assertEqual(len(seen),3)
        self.assertEqual(len(events),3)
        self.assertFalse(f.raw.cancel.is_set())

    def test_unknown_state_times_out_without_toggle_and_keeps_raw_owner_usable(self):
        f,status,_,_,_=self.exercise(missing=True)
        self.assertFalse(status['disabled_observed'])
        self.assertEqual(status['reserved_key_inputs'],0)
        self.assertFalse(f.raw.cancel.is_set())
        self.assertLessEqual(f.clock.now-50.,10.1)

    def test_preexisting_cancel_never_restores_input(self):
        f,status,_,_,_=self.exercise(cancelled=True)
        self.assertFalse(status['disabled_observed'])
        self.assertEqual(status['reserved_key_inputs'],0)
        self.assertTrue(f.raw.cancel.is_set())


if __name__=='__main__':unittest.main()
