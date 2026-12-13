import unittest
from tools.audit_parallel_helm_receipts import audit


def frame(n, throttle, rudder):
    return dict(sequence=n, session='s', battle_serial=1, own_ship={'uiId':5}, game_clock=n*.5,
                components={'global':{'cruise':[{'data':dict(type=i,state=v)}
                                                for i,v in enumerate((throttle,rudder))]}})


def event(n, key):
    return dict(kind='scoped_input', receipt=dict(kind='navigation_key', observed_sequence=n,
                input_inserted=True, key=key, now_game=n*.5+.1))


class HelmReceiptAudit(unittest.TestCase):
    def test_simultaneous_independent(self):
        result=audit([frame(1,0,0), frame(2,0,1), frame(3,1,1)], [event(1,'w'),event(1,'e')])
        self.assertEqual([r['ack_frame'] for r in result['inputs']], [3,2])
        self.assertEqual(result['paired_inputs'],[dict(frame=1,spread_ms=0)])

    def test_no_false_positive(self):
        result=audit([frame(1,0,0), frame(2,2,0)], [event(1,'w'),event(1,'e'),event(2,'q')])
        self.assertEqual([r['status'] for r in result['inputs']], ['unexpected','superseded','no_observation'])

    def test_cross_session(self):
        with self.assertRaises(ValueError):
            audit([frame(1,0,0),dict(frame(2,1,0),session='other')], [event(1,'w')])
