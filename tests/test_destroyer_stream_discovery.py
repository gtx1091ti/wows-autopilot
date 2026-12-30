"""Two groups in the water at once; no assumed order of IDs or launch delay."""
from dataclasses import replace
from math import nan
import random
from unittest import TestCase

from experiments.destroyers.crossing import MEASURED
from experiments.destroyers.motion import KNOT, XY, unit
from experiments.destroyers.stream import Ray
from experiments.destroyers.stream_discovery import associate


def artificial(speed=75.,positions=(XY(0.,-.05),XY(.01,.01))):
    pivots=[(1.15,positions[0]),(1.32,positions[1])]
    rows=[]
    # Deliberately far from the old launch template; a known-ammo lookup
    # or a fixed shot-ID split is incorrect for this input.
    for j,(stamp,base) in enumerate(pivots):
        for i,t in enumerate((.280,.497,.705)):
            heading=92.4+1.6*i+j*6.
            start=stamp+t+.063+.002*j
            axis=unit(heading)
            source=base+axis*(speed*KNOT*.063)+unit(heading+90.)*(.006-.006*i)
            rows.append(Ray(((23,1,18),(5,9,3))[j][i], start,start+1.2,source,
                            source+axis*(speed*KNOT*1.2)))
    return pivots,rows


class BlindObservation(TestCase):
    def test_reconstruct_permutations_and_both_orders(self):
        table=MEASURED.copy()
        rng=random.Random(323)
        for speed in (60.,75.,78.75):
            for positions in ((XY(0.,-.05),XY(.01,.01)),(XY(0.,0.),XY(0.,-.037))):
                pivots,rays=artificial(speed,positions)
                for _ in range(15):
                    scrambled=rng.sample(rays,len(rays))
                    result=associate(scrambled,pivots,speed)
                    self.assertEqual(result.rays,tuple(rays))
                    self.assertGreater(result.alternative_m,result.residual_m)
                    self.assertAlmostEqual(result.residual_m,.002*speed*KNOT*1000)
        self.assertEqual(MEASURED,table)

    def test_reject_missing_and_inconsistent_history(self):
        pivots,rays=artificial()
        for limits in (pivots[:1],pivots[::-1],[(1.,XY(nan,0.)),pivots[1]]):
            with self.assertRaises(ValueError):
                associate(rays,limits,75.)
        for sample in (rays[:5],rays+[rays[0]],rays[:-1]+rays[:1],
                       [replace(rays[0],end=rays[0].start)]+rays[1:]):
            with self.assertRaises(ValueError):
                associate(sample,pivots,75.)
        for speed in (nan,0.,60.):
            with self.assertRaises(ValueError):
                associate(rays,pivots,speed)

    def test_no_resolution_when_two_equivalent_pivots_overlap(self):
        pivots,rays=artificial()
        # The groups cannot be identified if the paths are numerically
        # identical at the two receipts, even with distinct entity IDs.
        ambiguous=rays[:3]+[replace(r,shot=50+i) for i,r in enumerate(rays[:3])]
        with self.assertRaises(ValueError):
            associate(ambiguous,[(1.15,XY(0.,0.)),(1.151,XY(0.,0.))],75.)
