"""Small recorded sequences for the read-only VM input audit."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from tools.audit_guest_helm_input import audit


def receipt(seq, key):
    kind = 'camera_key' if key == 'shift' else 'navigation_key'
    return dict(kind='scoped_input', receipt=dict(kind=kind, key=key, observed_sequence=seq,
                now_game=seq*.5+.02, input_inserted=True))


class GuestHelmAuditTests(unittest.TestCase):
    def report(self, observations, events):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            frames = []
            for n,gear,rudder,zoom in observations:
                cruise=[dict(data=dict(type=index,state=state,value=0))
                        for index,state in enumerate((gear,rudder))]
                camera=[dict(data=dict(yaw=.1*n,isBinocular=zoom))]
                frames.append(dict(sequence=n,game_clock=n*.5,components={'global':dict(cruise=cruise,camera=camera)}))
            for name,rows in [('director-frames',frames),('director-training',events)]:
                (root/(name+'.jsonl')).write_text(''.join(json.dumps(r)+'\n' for r in rows),encoding='utf8')
            return audit(root)

    def test_parallel_and_camera_input_need_independent_state_changes(self):
        rows=[(n,0,int(n>1),n>2) for n in range(1,9)]
        report=self.report(rows,[receipt(1,'w'),receipt(1,'e'),receipt(1,'shift')])
        self.assertEqual(report['summary']['by_key']['w'],{'unchanged':1})
        self.assertEqual(report['summary']['by_key']['e'],{'matched':1})
        self.assertEqual(report['summary']['shift'],{'matched':1})
        self.assertEqual(report['summary']['verified_focus'],0)

    def test_earlier_attempt_cannot_claim_a_later_step(self):
        rows=[(n,int(n>3),0,False) for n in range(1,6)]
        report=self.report(rows,[receipt(1,'w'),receipt(3,'w')])
        self.assertEqual([o['status'] for o in report['keys']],['unchanged','matched'])
        self.assertEqual(report['keys'][1]['at_frame'],4)

    def test_wrong_direction_skips_and_unpaired_changes_stay_distinct(self):
        rows=[(1,0,0,False),(2,2,1,False),(4,3,1,False)]
        report=self.report(rows,[receipt(1,'w'),receipt(2,'w')])
        self.assertEqual([o['status'] for o in report['keys']],['unexpected','journal_gap'])
        self.assertEqual(report['unpaired'],[[2,1,0,1]])

