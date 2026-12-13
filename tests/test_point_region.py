import unittest,random
from math import hypot
from wows_autopilot.point_region import diameter,minimax_member_index


class PointRegionTests(unittest.TestCase):
    def test_hull_calculation_matches_full_candidate_comparison(self):
        rng=random.Random(710)
        cases=[[(0,0)],[(0,0),(0,0),(1,0),(2,0)],[(0,0),(1,0),(0,1),(1,1),(.5,.5)]]
        cases += [[(rng.random(),rng.random()) for _ in range(n)] for n in (10,50,300)]
        for points in cases:
            expected=max(hypot(a[0]-b[0],a[1]-b[1]) for a in points for b in points)
            index=min(range(len(points)),key=lambda i:max(hypot(points[i][0]-p[0],points[i][1]-p[1]) for p in points))
            self.assertAlmostEqual(diameter(points),expected)
            self.assertEqual(minimax_member_index(points),index)


if __name__=='__main__':unittest.main()
