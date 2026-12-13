import unittest
from math import pi
from wows_autopilot.coarse_aim_points import ShipDimensions,local_anchors,world_anchors

class CoarseAimPointsTests(unittest.TestCase):
    def test_five_points_follow_length_height_and_waterline(self):
        d=ShipDimensions(263,8,0,'current Yamato GameParams')
        p=local_anchors(d);self.assertEqual(len(p),5)
        self.assertGreater(p['bow'][2],0);self.assertLess(p['stern'][2],0)
        self.assertLess(p['waterline_belt'][1],p['upper_belt'][1])
        self.assertLess(p['upper_belt'][1],d.deck_height)
        self.assertGreater(p['superstructure'][1],d.deck_height)
        higher=local_anchors(ShipDimensions(263,10,2))
        for name in p:self.assertAlmostEqual(higher[name][1]-p[name][1],2)

    def test_deck_and_waterline_are_independent_references(self):
        from wows_autopilot.coarse_aim_points import region_anchors
        for deck in (6.,13.5,16.5):
            a=region_anchors(ShipDimensions(240,deck))
            self.assertAlmostEqual(a['superstructure'][1],deck+4.8)
            for key in ('waterline_belt','forward_waterline_belt','aft_waterline_belt','bow_low','stern_low'):
                self.assertAlmostEqual(a[key][1],.72)
            for key in ('upper_belt','forward_upper_belt','aft_upper_belt'):
                self.assertAlmostEqual(a[key][1],3.9)
        self.assertLess(region_anchors(ShipDimensions(100,3))['upper_belt'][1],3)

    def test_target_switch_uses_its_own_pose_and_explicit_scale(self):
        d=ShipDimensions(263,8)
        a=world_anchors(d,(100,0,200),0,1/15)
        b=world_anchors(d,(-100,0,-200),pi/2,1/15)
        self.assertAlmostEqual(a['bow'][0],100)
        self.assertAlmostEqual(b['bow'][2],-200)
        self.assertAlmostEqual(a['bow'][2]-200,b['bow'][0]+100)
