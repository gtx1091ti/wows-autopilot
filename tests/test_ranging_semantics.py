import copy,json,unittest
from pathlib import Path
from wows_autopilot.runtime_paths import reviewed_evidence
from wows_autopilot.ranging_semantics import load_reviewed_ranging,ReviewedRangingSemantics
from wows_autopilot.main_lock_decoder import load_reviewed_main_lock
from wows_autopilot.aim_feedback import extract_query
ROOT=Path(__file__).resolve().parents[1]

class RangingSemanticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.review=load_reviewed_ranging(ROOT);cls.lock=load_reviewed_main_lock(ROOT)
        cls.frames={f['sequence']:f for f in (json.loads(x) for x in reviewed_evidence(ROOT,cls.review.review['source_jsonl']).read_text(encoding='utf-8').splitlines())}

    def test_real_locked_far_sea_retains_corrected_trajectory_and_nonzero_height(self):
        frame=self.frames[95];lock=self.lock.observe(frame)
        self.assertFalse(extract_query(frame,lock.target_id,lock.target_id)['usable_for_fire_feedback'])
        result=extract_query(frame,lock.target_id,lock.target_id,ranging_semantics=self.review)
        self.assertTrue(result['usable_for_fire_feedback'])
        self.assertFalse(result['range_diagnostic']['consistent'])
        self.assertAlmostEqual(result['query'].flight_time_game_s,6.48)
        self.assertGreater(result['query'].hit_height_native,1)

    def test_unlock_and_unreviewed_scope_cannot_bypass_pairing_check(self):
        self.assertFalse(extract_query(self.frames[96],39729,None,ranging_semantics=self.review)['usable_for_fire_feedback'])
        for key,value in (('scenario','domination_3point'),('battleType','AsymmetricBattle')):
            frame=copy.deepcopy(self.frames[95]);frame['components']['global']['battleInfo'][0]['data'][key]=value
            self.assertFalse(extract_query(frame,39729,39729,ranging_semantics=self.review)['usable_for_fire_feedback'])

    def test_changed_evidence_is_not_accepted(self):
        with self.assertRaises(ValueError):ReviewedRangingSemantics(self.review.review,b'{}')
