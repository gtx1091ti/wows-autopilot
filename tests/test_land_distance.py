import unittest
import numpy as np
from wows_autopilot.land_distance import LandDistance


class LandDistanceTests(unittest.TestCase):
    def test_face_and_corner_on_rectangular_map(self):
        mask=np.zeros((4,4),dtype=bool);mask[1,1]=True
        f=LandDistance(mask,dict(x=0,y=0,width=1,height=1),.8,.4)
        self.assertLessEqual(max(f.dx,f.dn),.05)
        self.assertAlmostEqual(f.at(-.1,.05),-.05,places=7)
        self.assertAlmostEqual(f.at(0,.05),0,places=7)
        self.assertAlmostEqual(f.at(.05,-.05),2**.5*.05,places=7)
        with self.assertRaises(ValueError):f.at(.401,0)

    def test_background_crop_has_its_own_world_origin(self):
        mask=np.tile([True,True,False,False],(4,1))
        f=LandDistance(mask,dict(x=-.5,y=-.25,width=2,height=1.5),.6,.4)
        self.assertAlmostEqual(f.at(.1,0),.1,places=6)
        self.assertAlmostEqual(f.at(-.1,0),-.1,places=6)
