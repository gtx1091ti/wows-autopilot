from types import SimpleNamespace
import unittest

from wows_autopilot.capture_zones import ZoneTimeline


class CaptureZoneAxesTests(unittest.TestCase):
    def test_projection_recalibration_preserves_radius_and_ownership_on_rectangular_map(self):
        timeline=ZoneTimeline()
        timeline.left=90
        timeline.zones[22]={'initial':{'index':1,'team':1,'radius':110.,'inner':20.},
                            'created_left':None,'events':[(92,'team',0,12.)],'x':-200.,'z':100.}
        zone={'id':1,'x':.25,'y':.5}
        frame={'own_ship':{'teamId':0},'battle_statistics':{'timeLeft':91}}
        static={'bounds_native':{'xmin':-600.,'xmax':1000.,'zmin':-300.,'zmax':500.}}
        affine={'method':'owned_projection_affine_axes','verified':True,'top_left_native':{'x':-600.,'z':500.},
                'width_native':1600.,'height_native':800.}
        for calibration in (static,affine):
            w=SimpleNamespace(map_calibration=calibration,native_unit_km=.03)
            d=timeline.apply(zone,frame,w)
            self.assertEqual(d['owner'],'ally')
            self.assertAlmostEqual(d['radius_km'],3.3)
            self.assertEqual((d['radius_x'],d['radius_y']),(110/1600,110/800))
            self.assertEqual((d['inner_x'],d['inner_y']),(20/1600,20/800))
        frame['battle_statistics']['timeLeft']=92
        self.assertEqual(timeline.apply(zone,frame,w)['owner'],'unknown')
