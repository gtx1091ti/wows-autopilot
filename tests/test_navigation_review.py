"""The sandbox is a diagnostic channel; it never owns game input."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from wows_autopilot.battle_status import navigation_review
from wows_autopilot.replay_retention import discard_cancelled_preflight


class ReviewTests(unittest.TestCase):
    def test_no_reused_hold(self):
        p = {'sourceSequence':10,'execution':{'steeringProposal':{'gear':3,'rudder':0},
             'torpedoEvasion':{'state':'deferred','reason':'no_navigable_program',
                                'planned':{'evaluated':169,'terrainRejected':169}}}}
        d = {'navigation':{'execution_hold':True,'latest_execution_validation':{
            'source_sequence':10,'proposed_key':'s','allowed':False,
            'hazards':[{'kind':'public_obstacle'},{'kind':'public_obstacle'}],
            'trajectories':[{'points':[1,2,3]}]}}}
        current = navigation_review(p,d,10)
        self.assertTrue(current['held'])
        self.assertEqual(current['terrain_rejected'],169)
        self.assertEqual(current['reasons'],['public_obstacle'])
        self.assertNotIn('points',json.dumps(current))
        self.assertNotIn('held',navigation_review(p,d,11))

    def test_display_repeats_do_not_reclassify_an_accepted_decision(self):
        from tools.review_compact_navigation import review
        first=dict(capture_id='test',source_frame=1,state='running',sandbox={'map':{'name':'m'}},
                   collision_warning_level=4,input_handoff=True,
                   navigation_review={'proposal_seq':1,'acceptance_ms':222},
                   engagement_line={'account':{'currentlyVisible':8}})
        repeat=dict(first,collision_warning_level=None,input_handoff=False,
                    engagement_line={'account':{'currentlyVisible':2}})
        final=dict(repeat,source_frame=2,state='ended',engagement_line=None,
                   navigation_review={'proposal_seq':2,'acceptance_ms':200})
        result=review(iter([first,repeat,final]))
        self.assertEqual(result['collision_level_4'],1)
        self.assertTrue(result['handoff'])
        self.assertEqual(result['decisions'],2)
        self.assertEqual(result['all_accepted_ms']['median'],211)
        self.assertEqual(list(result['acceptance_ms_by_visible']),['7+'])

    def test_cancelled_unused_only(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            capture='asymmetric-battle-20261213T131754806225Z'
            record=dict(capture_id=capture,state='cancelled_before_start',native_inputs=0)
            d=root/'evidence/telemetry/trials'/capture
            d.mkdir(parents=True)
            (d/'preflight-cancelled.json').write_text(json.dumps(record))
            (d/'previous-fields.json').write_text('{}')
            for name in ('port-queue-attempt.json','battle-sandbox.jsonl.gz','extra.txt'):
                (d/name).touch()
                self.assertFalse(discard_cancelled_preflight(root,record))
                self.assertTrue((d/name).exists())
                (d/name).unlink()
            self.assertFalse(discard_cancelled_preflight(root,dict(record,native_inputs=1)))
            self.assertFalse(discard_cancelled_preflight(root,dict(record,capture_id='../bad')))
            self.assertTrue(discard_cancelled_preflight(root,record))
            self.assertFalse(d.exists())
