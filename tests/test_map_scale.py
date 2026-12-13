import unittest
from math import hypot
from wows_autopilot.map_scale import MapScaleEstimator


class MapScaleTests(unittest.TestCase):
    def test_different_square_maps_have_independent_scales(self):
        estimator=MapScaleEstimator()
        for name,size in [('synthetic_a',36),('synthetic_b',42),('synthetic_c',48)]:
            estimator.add(('build',name,'scenario'),1,.3,.4,size*.5)
            result=estimator.solve(True)
            self.assertAlmostEqual(result['width_km'],size)
            self.assertAlmostEqual(result['height_km'],size)
            self.assertEqual(result['samples'],1)

    def test_rectangular_map_requires_independent_directions(self):
        estimator=MapScaleEstimator()
        estimator.add('rectangle',1,.3,.4,hypot(.3*30,.4*50))
        self.assertIsNone(estimator.solve()['width_km'])
        estimator.add('rectangle',2,.5,.1,hypot(.5*30,.1*50))
        result=estimator.solve()
        self.assertAlmostEqual(result['width_km'],30)
        self.assertAlmostEqual(result['height_km'],50)

    def test_many_collinear_samples_do_not_prove_rectangular_dimensions(self):
        estimator=MapScaleEstimator()
        for i in range(1,11):estimator.add('map',i,.02*i,.04*i,hypot(.02*i*30,.04*i*50))
        self.assertIsNone(estimator.solve()['width_km'])

    def test_conflicting_distances_are_rejected(self):
        estimator=MapScaleEstimator()
        estimator.add('map',1,.3,.4,18)
        estimator.add('map',2,.3,.4,28)
        self.assertIsNone(estimator.solve(True)['width_km'])

    def test_duplicate_samples_do_not_inflate_evidence(self):
        estimator=MapScaleEstimator()
        for _ in range(4):estimator.add('map','same-frame',.3,.4,18)
        self.assertEqual(estimator.solve(True)['samples'],1)

    def test_reset_without_new_observation_drops_old_dimensions(self):
        estimator=MapScaleEstimator()
        estimator.add(('build1','map','mode'),1,.3,.4,18)
        estimator.reset(('build2','map','mode'))
        self.assertIsNone(estimator.solve(True)['width_km'])

    def test_invalid_numeric_observation_rejected(self):
        with self.assertRaises(ValueError):MapScaleEstimator().add('map',1,float('nan'),.1,10)
