import unittest
import numpy as np
from math import pi
from wows_autopilot.smooth_route import corner,construct,smooth_checked


class SmoothRouteTests(unittest.TestCase):
    def test_curvature_ramps_respect_turn_and_radius(self):
        for angle in (-120,-45,15,90,150):
            c=corner(angle*pi/180,1.1,.45)
            self.assertLess(abs(c['angles'][-1]-angle*pi/180),.001)
            self.assertLessEqual(max(abs(c['curvature'])),1/1.1+1e-8)
            self.assertLess(abs(c['curvature'][1]),.05)
            self.assertLess(abs(c['curvature'][-1]),.05)

    def test_short_corner_cannot_silently_reduce_turning_radius(self):
        with self.assertRaises(ValueError):construct([(0,0),(0,.2),(.2,.2)],radius=1.1)

    def test_land_rejection_is_preserved(self):
        self.assertFalse(smooth_checked([(0,0),(0,3),(3,3)],lambda state:-.1)['available'])
        good=smooth_checked([(0,0),(0,3),(3,3)],lambda state:1.)
        self.assertTrue(good['available']);self.assertTrue(np.allclose(good['points'][[0,-1]],[[0,0],[3,3]]))
