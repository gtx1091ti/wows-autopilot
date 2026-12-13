import unittest
from types import SimpleNamespace as NS
from tools.watch_feedback_capture import monitor


class FeedbackWatchTests(unittest.TestCase):
    def test_f12_requests_probe_pause_without_emitting_input(self):
        pauses=[]
        def check():raise RuntimeError('F12 emergency stop')
        guard=NS(assert_target=check,send=lambda *a:self.fail('input emitted'))
        r=monitor({'maximum_total_wall_seconds':10,'capture_id':'x'},guard,lambda name:None,pauses.append,clock=lambda:0)
        self.assertEqual(len(pauses),1);self.assertIn('F12',r['reason']);self.assertEqual(r['gameplay_inputs'],0)

    def test_closed_capture_does_not_claim_ship_stopped_or_release_user_keys(self):
        guard=NS(assert_target=lambda:None,send=lambda *a:self.fail('input emitted'))
        r=monitor({'maximum_total_wall_seconds':10,'capture_id':'x','probe_source_sha256':'abc'},guard,
                  lambda name:{'loaded_source_sha256':'abc','state':'paused','capture_limits':{'id':'x'},'reason':'terminal_tail_complete'},
                  lambda row:self.fail('unneeded pause'),clock=lambda:0)
        self.assertEqual(r['state'],'probe_paused');self.assertFalse(r['ship_stop_confirmed'])

    def test_missing_or_mismatched_loaded_source_fails_binding(self):
        for digest in (None, 'different'):
            receipt={'state':'paused','capture_limits':{'id':'x'},'loaded_source_sha256':digest}
            r=monitor({'maximum_total_wall_seconds':1,'capture_id':'x','probe_source_sha256':'expected'},
                      NS(assert_target=lambda:None),lambda name:receipt,self.fail,clock=lambda:0)
            self.assertEqual(r['state'],'binding_mismatch')
            self.assertEqual(r['pause_receipt'],receipt)
