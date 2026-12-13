"""feedback.md 33: a live battle never ends on an internal error; only operator stop / closed runtime / revoked scope."""
import threading,unittest
from types import SimpleNamespace as NS

from wows_autopilot import combat_runtime as cr


class Actor:
    def __init__(self):self.stopped=True;self.interrupts=[]
    def interrupt(self,reason):self.interrupts.append(reason)


def runtime(error):
    rt=object.__new__(cr.CombatRuntime)
    rt.clock=lambda:100.;rt.actor=Actor();rt.controller=NS(execution_failed=True)
    rt.acquisition=NS(reset=lambda:None);rt.exchange=NS(pending=1);rt.mode='aim';rt.events=[]
    rt.closed=False;rt.training_gate=NS(scope=NS(revoked=False),discard_decision=lambda:None);rt.world=NS(sequence=9)
    rt.identity=('battle',1,9);rt.submitted_identity=('x',);rt._waiting_for_new_lease=False;rt._secondary_want=1;rt._secondary_blockers_reported=1
    rt._error_streak=0;rt._last_error_at=-1e9;rt.recovered_errors=0
    def boom(*a,**k):raise error
    rt._step=boom
    return rt


class IO:
    def __init__(self):self.raw=NS(cancel=threading.Event());self.released=0
    def release_all(self):self.released+=1
    def check(self):pass


class RuntimeNoExitTests(unittest.TestCase):
    def test_lease_race_at_commit_is_recovered(self):
        rt=runtime(ValueError('original strategic training lease unavailable: fire'));io=IO()
        for _ in range(30):rt.step({},None,io)
        self.assertEqual(rt.recovered_errors,30)
        self.assertFalse(rt.actor.stopped);self.assertFalse(rt.controller.execution_failed)
        self.assertEqual(rt.submitted_identity,rt.identity);self.assertIsNone(rt.decision);self.assertTrue(rt._waiting_for_new_lease)
        self.assertEqual(rt.events[-1]['kind'],'runtime_error_recovered')

    def test_any_exception_type_is_recovered(self):
        for error in (KeyError('x'),TypeError('y'),RuntimeError('main executor stopped before mouse-down'),ZeroDivisionError()):
            rt=runtime(error);rt.step({},None,IO())
            self.assertEqual(rt.recovered_errors,1,error)

    def test_operator_stop_and_closed_runtime_still_exit(self):
        rt=runtime(ValueError('boom'));io=IO();io.raw.cancel.set()
        with self.assertRaises(ValueError):rt.step({},None,io)
        rt=runtime(ValueError('training scope revoked: Escape'))
        with self.assertRaises(ValueError):rt.step({},None,IO())
        rt=runtime(ValueError('boom'));rt.training_gate.scope.revoked=True
        with self.assertRaises(ValueError):rt.step({},None,IO())


if __name__=='__main__':unittest.main()
