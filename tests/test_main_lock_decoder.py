import copy,json,unittest
from pathlib import Path
from wows_autopilot.runtime_paths import reviewed_evidence
from wows_autopilot.main_lock_decoder import load_reviewed_main_lock,ReviewedMainLockDecoder

ROOT=Path(__file__).resolve().parents[1]

class MainLockDecoderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.decoder=load_reviewed_main_lock(ROOT)
        cls.frames={f['sequence']:f for f in (json.loads(line) for line in reviewed_evidence(ROOT,cls.decoder.review['source_jsonl']).read_text(encoding='utf-8').splitlines())}

    def test_real_four_transitions_bind_current_frame_without_fire_permission(self):
        for action in self.decoder.review['actions']:
            frame=self.frames[action['after_sequence']];result=self.decoder.observe(frame)
            if action['expected_after_target_id'] is None:self.assertIsNone(result)
            else:
                self.assertEqual(result.target_id,38657)
                self.assertEqual(result.source_frame,frame['sequence'])
                self.assertTrue(result.semantics_verified)

    def test_scope_does_not_expand_to_other_build_ship_mode_or_multiple_enemies(self):
        original=self.frames[62]
        for condition in ('build','ship','mode','multi','weapon','unspotted'):
            f=copy.deepcopy(original)
            if condition=='build':f['game_version']='different'
            elif condition=='ship':f['own_ship']['parameter_binding']['parameter_id']=123
            elif condition=='mode':f['components']['global']['battleInfo'][0]['data']['battleType']='AsymmetricBattle'
            elif condition=='multi':f['visible_ships'].append(dict(next(s for s in f['visible_ships'] if s['uiId']==38657),uiId=999))
            elif condition=='weapon':f['components']['global']['selfVehicle'][0]['data']['selectedWeapon']=2
            elif condition=='unspotted':f['visible_ships']=[s for s in f['visible_ships'] if s['uiId']!=38657]
            self.assertIsNone(self.decoder.observe(f),condition)

    def test_evidence_tampering_does_not_get_verified(self):
        with self.assertRaises(ValueError):ReviewedMainLockDecoder(self.decoder.schema,self.decoder.review,b'{}')
        review=copy.deepcopy(self.decoder.review);review['actions']=review['actions'][:1]
        with self.assertRaises(ValueError):ReviewedMainLockDecoder(self.decoder.schema,review,reviewed_evidence(ROOT,review['source_jsonl']).read_bytes())

    def test_multitarget_scope_requires_separate_evidence_and_returns_observed_id(self):
        decoder=load_reviewed_main_lock(ROOT,allow_multi_target=True);review=decoder.multi_target_review
        frames={f['sequence']:f for f in (json.loads(s) for s in reviewed_evidence(ROOT,review['source_jsonl']).read_bytes().splitlines())}
        for segment in review['segments']:
            frame=frames[segment['sequences'][0]]
            self.assertIsNone(self.decoder.observe(frame))
            self.assertEqual(decoder.observe(frame).target_id,segment['expected_target_id'])
        with self.assertRaisesRegex(ValueError,'unreviewed'):decoder.enable_multi_target(review,b'{}')

    def test_visible_subset_does_not_lose_valid_lock_or_resurrect_hidden_target(self):
        decoder=load_reviewed_main_lock(ROOT,allow_multi_target=True);review=decoder.multi_target_review
        frames={f['sequence']:f for f in (json.loads(s) for s in reviewed_evidence(ROOT,review['source_jsonl']).read_bytes().splitlines())}
        segment=review['segments'][0];f=copy.deepcopy(frames[segment['sequences'][0]])
        target=segment['expected_target_id'];own=f['own_ship']['uiId']
        other=next(s['uiId'] for s in f['visible_ships'] if s['uiId'] not in (own,target))
        f['visible_ships']=[s for s in f['visible_ships'] if s['uiId']!=other]
        self.assertEqual(decoder.observe(f).target_id,target)
        f['visible_ships']=[s for s in f['visible_ships'] if s['uiId']!=target]
        self.assertIsNone(decoder.observe(f))
