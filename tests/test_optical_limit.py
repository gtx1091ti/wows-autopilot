"""Replay geometry on a 1536 x 867 UI stage. No client access."""
from copy import deepcopy
from math import hypot
from types import SimpleNamespace as NS
from unittest import TestCase

from wows_autopilot.optical_limit import at_range_stop,constrain_height
from wows_autopilot.fixed_ammo import fixed_round
from wows_autopilot.ship_identity import MARCEAU


class OpticalLimit(TestCase):
    def setUp(self):
        # R01, frame 594. The four mounted guns were all ready but the
        # requested deck point was above the measured elevation stop.
        self.m=dict(target_ui_id=38455,observed_game_clock=435.00438142195344,
            position_native=(-14.4620034208,0.,-31.788062708),
            camera_center_native=(229.6491983,7.604379389,255.32959294),
            camera_rotation_world_to_view=[[0.,0.,0.],[0.,0.,0.],[-.639935981,-.019713158,-.76817533]])
        self.gun=dict(x=230.883605957,y=.388,z=252.189941406)
        self.prep=dict(measurement=self.m,native_unit_km=.03,weapon_observation=dict(hoop=dict(gunPos=self.gun)))
        self.lead=dict(observed_at=self.m['observed_game_clock'],target_id=38455,
            aim_part='deck',aim_height_m=7.95,offset_native_world=[6.6404027,.53,2.0553905],
            impact_selection=dict(anchor_m=(0.,7.95,0.),impact_pose={'range_km':11.082},
                                  weapon_release_authorized=False))
        self.ammo=fixed_round(MARCEAU,4222600016)
        self.dim=NS(waterline_height=0.)

    def test_live_limit_uses_gun_origin_and_leaves_horizontal_solution_untouched(self):
        prior=deepcopy(self.lead)
        current=constrain_height(self.lead,self.prep,self.ammo,self.dim,11.5)
        old=self.lead['offset_native_world']
        x,y,z=current['offset_native_world']
        self.assertEqual((x,z),(old[0],old[2]))
        self.assertAlmostEqual(current['aim_height_m'],4.12714,places=4)
        self.assertEqual(current['impact_selection']['anchor_m'],(0.,current['aim_height_m'],0.))
        self.assertEqual(self.lead,prior)
        point=[a+b for a,b in zip(self.m['position_native'],(x,y,z))]
        cx,cy,cz=self.m['camera_center_native']
        k=cy/(cy-point[1])
        self.assertAlmostEqual(.03*hypot(cx+k*(point[0]-cx)-self.gun['x'],
                                         cz+k*(point[2]-cz)-self.gun['z']),11.5)
        self.assertFalse(current['impact_selection']['weapon_release_authorized'])
        self.assertEqual(current,constrain_height(self.lead,self.prep,self.ammo,self.dim,11.5))

    def test_fitted_range_instead_of_fixed_reticle_overrun(self):
        # Khabarovsk frame 894. Current target 12.9 km, projected 13.267,
        # UI 13.61, rotated but unreachable on all four mounts.
        m=dict(self.m,position_native=[240.09671231,0.,-45.47292447],
               camera_center_native=[624.47557366,13.50860668,-235.88019226],
               camera_rotation_world_to_view=[[0.]*3,[0.]*3,[-.893402107,-.029900893,.448261767]])
        gun=dict(x=624.86004639,z=-238.53445435)
        prep=dict(self.prep,measurement=m,weapon_observation={'hoop':{'gunPos':gun}})
        lead=dict(self.lead,aim_part='superstructure',aim_height_m=10.5,
                  offset_native_world=(-9.495544731,.7,7.27088845),
                  impact_selection=dict(anchor_m=(0.,10.5,0.),impact_pose={'range_km':13.26709566},
                                        weapon_release_authorized=False))
        shell=fixed_round(4179506640,4227842512)
        result=constrain_height(lead,prep,shell,self.dim,13.488000703454015)
        self.assertAlmostEqual(result['aim_height_m'],3.33008,places=4)
        self.assertEqual(result['offset_native_world'][::2],lead['offset_native_world'][::2])
        self.assertFalse(result['impact_selection']['weapon_release_authorized'])
        for ray in ((.893402107,-.029900893,-.448261767),(-.893402107,-.001,.448261767)):
            m['camera_rotation_world_to_view'][2]=ray
            self.assertIs(constrain_height(lead,prep,shell,self.dim,13.4880007),lead)

    def test_requires_same_live_observation_range_and_supported_pattern(self):
        for prep,ammo,reach in (({},self.ammo,11.5),(self.prep,self.ammo,None),
                (self.prep,self.ammo,13.),(self.prep,self.ammo,10.5),
                (self.prep,NS(kind='AP'),11.5),(self.prep,NS(kind='CS',pattern=lambda k:(1,2,10)),11.5),
                (dict(self.prep,native_unit_km=.025),self.ammo,11.5),
                (dict(self.prep,measurement=dict(self.m,target_ui_id=3)),self.ammo,11.5),
                (dict(self.prep,measurement=dict(self.m,observed_game_clock=1.)),self.ammo,11.5)):
            self.assertIs(constrain_height(self.lead,prep,ammo,self.dim,reach),self.lead)
        self.assertIs(constrain_height(self.lead,self.prep,self.ammo,NS(waterline_height=5.),11.5),self.lead)
        self.assertIsNone(at_range_stop(self.m,self.gun,(-7.,.1,-29.),.03,11.5))

    def test_only_the_current_shells_reachable_column_can_change(self):
        modified=constrain_height(self.lead,self.prep,NS(kind='CS',pattern=lambda k:(83,42,16)),self.dim,11.5)
        self.assertIn('original_height_m',modified)
        self.assertEqual(modified['aim_part'],self.lead['aim_part'])
        self.assertLess(modified['aim_height_m'],self.lead['aim_height_m'])
        for point in ((-90.,.53,-60.),(50.,-.03,70.),(float('inf'),1.,0.)):
            self.assertIsNone(at_range_stop(self.m,self.gun,point,.03,11.5))
