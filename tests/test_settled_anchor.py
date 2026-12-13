from types import SimpleNamespace as NS
import unittest
from wows_autopilot.world_state import SettledMapAnchor,own_navigation_position


class SettledAnchorTests(unittest.TestCase):
    def setUp(self):
        self.observer=SettledMapAnchor()
        self.ship=NS(entity_id=2,own=True,map_xy=(.4,.25),native_xz=(-130.,260.))

    def sample(self,seq,*,stopped=True,crop=-690.,entity=2,unit=.03,context=1):
        proof=dict(method='static_map_current_frame_dimensions',scope='current_frame',
            width_km=42.,height_km=30.,width_native=1400.,height_native=1000.,
            bounds_native=dict(xmin=crop,zmax=510.),
            context=dict(source_frame=seq,game_clock=seq/2,session='s',battle_serial=context,map='M',scenario='a'))
        self.observer.observe(proof,entity,self.ship.native_xz,self.ship.map_xy,unit,stopped)
        w=NS(source_session='s',battle_serial=context,map_name='M',sequence=seq,
             map_calibration=proof,native_unit_km=unit)
        return own_navigation_position(w,self.ship,42.,30.)

    def test_independent_axes_and_stale_minimap_marker(self):
        self.assertEqual(self.sample(1)[2],'map_marker')
        self.assertEqual(self.sample(2)[2],'native_settled')
        self.ship.native_xz=(-128.,261.)
        east,north,kind=self.sample(3,stopped=False)
        self.assertEqual(kind,'native_settled')
        self.assertAlmostEqual(east,16.86)
        self.assertAlmostEqual(north,22.53)
        self.assertEqual(self.ship.map_xy,(.4,.25))

    def test_no_reuse_after_crop_context_ship_or_scale_change(self):
        for changes in [dict(crop=-689.),dict(context=2),dict(entity=3),dict(unit=.031)]:
            self.setUp()
            self.sample(1)
            self.assertEqual(self.sample(2)[2],'native_settled')
            self.assertEqual(self.sample(3,**changes)[2],'map_marker')

    def test_moving_takeover_gap_and_invalid_origin_cannot_bind(self):
        self.sample(1,stopped=False)
        self.assertEqual(self.sample(2,stopped=False)[2],'map_marker')
        self.sample(3)
        self.assertEqual(self.sample(5)[2],'map_marker')
        self.assertEqual(self.sample(6,crop=-680.)[2],'map_marker')
        self.assertEqual(self.sample(7,crop=-680.)[2],'map_marker')

