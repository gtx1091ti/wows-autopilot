import copy
import unittest
from tests import test_main_reload_observation as fixtures
from tools.review_main_reload_progress import review


class ReloadProgressReviewTests(unittest.TestCase):
    def frames(self,rate=1.):
        frame,schema=fixtures.MainReloadTests().fixture();result=[]
        for i in range(7):
            f=copy.deepcopy(frame);f['sequence']+=i;f['game_clock']+=i*.5
            for row in f['components']['global']['gun']:
                gun=row['data']
                if gun['type']!=0:continue
                gun['reload_progress']['progress']['value']=27-3*rate+i*.5*rate
                gun['state']=1 if i==6 else 3
            result.append(f)
        return result,schema

    def test_progress_rate_and_ready_edge_support_units_without_auto_promoting_live(self):
        frames,schema=self.frames();result=review(frames,schema)
        self.assertTrue(result['unit_semantics_supported'])
        self.assertFalse(result['live_verified'])
        self.assertEqual(len(result['ready_edges']),4)

    def test_wrong_rate_missing_edge_and_mixed_context_do_not_validate(self):
        for case in ('wrong_rate','missing_edge','mixed_context','missing_progress'):
            frames,schema=self.frames(2 if case=='wrong_rate' else 1)
            if case=='missing_edge':frames.pop()
            if case=='mixed_context':frames[-1]['session']='foreign'
            if case=='missing_progress':
                for f in frames:
                    for row in f['components']['global']['gun']:row['data'].pop('reload_progress',None)
            result=review(frames,schema)
            self.assertFalse(result['unit_semantics_supported'],case)
            self.assertFalse(result['live_verified'])

if __name__=='__main__':unittest.main()
