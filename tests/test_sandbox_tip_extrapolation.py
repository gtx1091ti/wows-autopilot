import unittest
from pathlib import Path
from types import SimpleNamespace
from wows_autopilot.land_distance import extrapolated_tips,LandDistance,hull_lengths


class TipExtrapolationTests(unittest.TestCase):
    def test_tip_offsets_follow_bound_ship_geometry(self):
        path=Path(__file__).resolve().parents[1]/'output/live-expanded-ship-catalog.json'
        lengths=hull_lengths(path,'13699633')
        field=SimpleNamespace(at=lambda x,n:n)
        for ship,expected in [('4074714928',.28205),('4284429648',.2949)]:
            tips=LandDistance.tips(field,0,0,0,lengths[ship]*.03/30)
            self.assertAlmostEqual(tips['bow'],expected)
            self.assertAlmostEqual(tips['stern'],-expected)
        self.assertEqual(hull_lengths(path,'wrong-build'),{})

    def test_rectangular_map_and_reverse_displacement(self):
        field=SimpleNamespace(tips=lambda x,n,h,half:{'bow':x,'stern':n})
        track=[dict(x=.52,y=.48,at=0),dict(x=.51,y=.49,at=.5),dict(x=.5,y=.5,at=1)]
        result=extrapolated_tips(field,40,30,180,track,1)
        self.assertAlmostEqual(result['bow'],-.096)
        self.assertAlmostEqual(result['stern'],-.072)

    def test_missing_gapped_and_stale_tracks_never_publish_an_estimate(self):
        field=SimpleNamespace(tips=lambda *args:self.fail('unqualified pose'))
        track=[dict(x=.5,y=.5,at=t) for t in [1,1.5,2]]
        self.assertIsNone(extrapolated_tips(field,40,30,0,track[1:],2))
        self.assertIsNone(extrapolated_tips(field,40,30,0,track,2.5))
        track[0]['at']=0
        self.assertIsNone(extrapolated_tips(field,40,30,0,track,2))
