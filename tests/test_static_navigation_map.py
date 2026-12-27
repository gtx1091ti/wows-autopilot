"""Offline geometry tests. Synthetic dimensions are never live calibration."""
import copy
from math import hypot
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace as NS
import unittest

import numpy as np

from wows_autopilot import static_navigation_map as module
from wows_autopilot.static_map_dimensions import StaticMapDimensions

ROOT = Path(__file__).resolve().parents[1]
Adapter = module.StaticNavigationMapAdapter


def fixture(name='15_NE_north', width=48., height=36., ratio=1., margin=(0.,0.)):
    map_name = 'IDS_SPACES/'+name.upper()
    frame = {'schema':2,'battle_started':True,'game_version':'15,11,0,13699633',
        'session':'explicit-synthetic-geometry-fixture','battle_serial':1,'sequence':10,'game_clock':100.,
        'utc':'2026-12-05 12:00:00.000000',
        'components':{'global':{'battleInfo':[{'data':{'mapName':map_name,'scenario':'synthetic_geometry_only'}}],
            'minimap':[{'entity_id':99,'data':{}}],
            'mapBorder':[{'entity_id':99,'data':{'ratio':ratio,'relativeMargin':{'x':margin[0],'y':margin[1]}}}]}}}
    proof = {'method':'independent_distance_constraints','map_key':[frame['session'],1,frame['game_version'],map_name,'synthetic_geometry_only'],
             'samples':8,'width_km':width,'height_km':height,'max_relative_residual':0.,'synthetic_fixture':True}
    world = NS(source_session=frame['session'],battle_serial=1,sequence=10,game_clock=100.,
        map_name=map_name,mode='TrainingBattle',map_width_km=width,map_height_km=height,map_calibration=proof,
        ships=[NS(own=True,alive=True,map_xy=(.5,.85))])
    return world, frame


class StaticNavigationMapTests(unittest.TestCase):
    def test_water_start_hidden_by_projection_uses_the_original_budget_and_full_coverage(self):
        # 13699633, asymmetric battle 19, source frame 372. Validate the
        # measured origin against the real map, with an offline frame binding.
        world,frame=fixture('57_RioDeJaneiro',42.,42.)
        world.ships[0].map_xy=(.5+9.169187622070313/42,.5-8.320023193359376/42)
        result=Adapter(ROOT).build_map(world,frame)
        report=result['report']
        self.assertTrue(result['usable_for_local_navigation'], report.get('reason'))
        self.assertAlmostEqual(report['origin_refinement']['initial_overlap_km'],.05762,places=4)
        self.assertLessEqual(report['obstacle_count'],64)
        self.assertEqual(report['coverage']['pixels_checked'],133232)
        self.assertTrue(report['coverage']['all_land_pixel_rectangles_covered'])
        self.assertEqual(result['public_map']['obstacles'],report['conservative_obstacles'])
        self.assertTrue(result['public_map']['searchWaypoints'])
        for pt in result['public_map']['searchWaypoints']:
            self.assertGreater(min(hypot(pt['x']-c['x'],pt['n']-c['n'])-c['radiusKm']
                                   for c in report['conservative_obstacles']),1.2)
        self.assertFalse(Adapter(ROOT,max_circles=1).build_map(world,frame)['usable_for_local_navigation'])

    def test_observed_water_spawn_inside_route_margin_connects_outward_without_erasing_land(self):
        mask=np.zeros((64,64),dtype=bool);mask[30:34,30:34]=True
        rect={'x':0.,'y':0.,'width':1.,'height':1.}
        circles=[{'x':0.,'n':0.,'radiusKm':2.}]
        points,report=module.reachable_search_points(mask,rect,36.,36.,circles,(2.3,0.))
        self.assertTrue(report['origin_requires_clearance_recovery'])
        self.assertAlmostEqual(report['origin_circle_clearance_km'],.3)
        self.assertTrue(all(hypot(p['x'],p['n'])>3.2 for p in points))
        self.assertTrue(module._segment_clear((2.3,0.),tuple(report['seed_point'][k] for k in ('x','n')),
            circles,report['origin_connection_clearance_km']))
        with self.assertRaises(ValueError):module.reachable_search_points(mask,rect,36.,36.,circles,(0.,0.))

    def test_ocean_empty_land_is_observed_not_an_unknown_asset_fallback(self):
        world, frame = fixture('00_CO_ocean',36.,36.)
        result = Adapter(ROOT).build_map(world,frame)
        self.assertTrue(result['usable_for_local_navigation'], result['report'])
        self.assertEqual(result['public_map']['obstacles'],[])
        self.assertTrue(result['report']['empty_playable_land_mask_observed'])
        self.assertGreater(len(result['public_map']['searchWaypoints']),0)
        self.assertFalse(result['report']['collision_geometry_verified'])
        self.assertFalse(result['report']['ballistic_occlusion_verified'])

    def test_real_north_and_faultline_alpha_have_complete_bounded_circle_coverage(self):
        for name in ('15_NE_north','17_NA_fault_line'):
            with self.subTest(name=name):
                world, frame = fixture(name)
                result = Adapter(ROOT).build_map(world,frame)
                self.assertTrue(result['usable_for_local_navigation'], result['report'])
                public, report = result['public_map'], result['report']
                self.assertEqual((public['widthKm'],public['heightKm']),(48.,36.))
                self.assertTrue(0<len(public['obstacles'])<=64)
                self.assertTrue(report['coverage']['all_land_pixel_rectangles_covered'])
                self.assertEqual(report['coverage']['uncovered_pixels'],0)
                self.assertGreater(report['playable_land_pixels'],0)
                self.assertLessEqual(len(public['searchWaypoints']),64)
                for p in public['searchWaypoints']:
                    self.assertGreater(min(24-abs(p['x']),18-abs(p['n'])),1.2)
                    self.assertTrue(all(hypot(p['x']-c['x'],p['n']-c['n'])>c['radiusKm']+1.2 for c in public['obstacles']))
                self.assertFalse(report['over_island_fire_known'])

    def test_pixel_mapping_uses_draw_rect_and_independent_world_axes(self):
        mask=np.zeros((10,20),dtype=bool);mask[2,5]=True
        rectangle={'x':-.1,'y':-.2,'width':1.2,'height':1.4}
        circles,count=module.cover_land(mask,rectangle,48.,36.,max_circles=1,target_radius_km=100.,land_margin_km=0.)
        self.assertEqual(count,1)
        self.assertAlmostEqual(circles[0]['x'],-12.96)
        self.assertAlmostEqual(circles[0]['n'],12.6)
        self.assertAlmostEqual(circles[0]['radiusKm'],hypot(2.88,5.04)/2)
        self.assertTrue(module.verify_land_coverage(mask,rectangle,48.,36.,circles)['all_land_pixel_rectangles_covered'])

    def test_many_islets_are_grouped_without_omission_when_budget_is_small(self):
        mask=np.zeros((12,12),dtype=bool);mask[1::3,1::3]=True
        rect={'x':0.,'y':0.,'width':1.,'height':1.}
        circles,count=module.cover_land(mask,rect,12.,12.,max_circles=4,target_radius_km=.5)
        self.assertEqual(count,16)
        self.assertLessEqual(len(circles),4)
        self.assertTrue(module.verify_land_coverage(mask,rect,12.,12.,circles)['all_land_pixel_rectangles_covered'])

    def test_ratio_never_creates_metric_dimensions(self):
        for change in ('missing','square','foreign_context','foreign_width'):
            with self.subTest(change=change):
                world,frame=fixture(ratio=1.)
                if change=='missing':world.map_calibration=None
                elif change=='square':world.map_calibration['method']='observed_square_aspect_and_distances'
                elif change=='foreign_context':world.map_calibration['map_key'][0]='another-battle'
                else:world.map_width_km=32.
                result=Adapter(ROOT).build_map(world,frame)
                self.assertFalse(result['usable_for_local_navigation'])
                self.assertIsNone(result['public_map'])

    def test_draw_rect_changes_image_placement_not_map_kilometers(self):
        world,frame=fixture(ratio=1.25,margin=(.1,.1))
        result=Adapter(ROOT).build_map(world,frame)
        self.assertTrue(result['usable_for_local_navigation'],result['report'])
        self.assertEqual((result['public_map']['widthKm'],result['public_map']['heightKm']),(48.,36.))
        self.assertEqual(result['report']['drawRect']['x'],-.125)
        self.assertTrue(result['report']['coverage']['all_land_pixel_rectangles_covered'])

    def test_incomplete_image_coverage_and_circle_budget_fail_closed(self):
        for kind in ('outside_image','budget','unknown_map'):
            with self.subTest(kind=kind):
                world,frame=fixture(ratio=.8 if kind=='outside_image' else 1.)
                if kind=='unknown_map':
                    world.map_name=frame['components']['global']['battleInfo'][0]['data']['mapName']='IDS_SPACES/99_UNKNOWN'
                    world.map_calibration['map_key'][3]=world.map_name
                adapter=Adapter(ROOT,max_circles=1 if kind=='budget' else 64)
                result=adapter.build_map(world,frame)
                self.assertIsNone(result['public_map'])
                self.assertFalse(result['usable_for_local_navigation'])
                self.assertTrue(result['report'].get('reason'))

    def test_map_is_static_when_own_moves_inside_same_proxy_water_component(self):
        world,frame=fixture('00_CO_ocean',48.,36.)
        adapter=Adapter(ROOT)
        first=adapter.build_map(world,frame)
        world=copy.deepcopy(world);frame=copy.deepcopy(frame)
        world.sequence=frame['sequence']=11;world.game_clock=frame['game_clock']=100.5
        world.ships[0].map_xy=(.51,.84)
        second=adapter.build_map(world,frame)
        self.assertEqual(first['public_map'],second['public_map'])

    def test_external_native_axis_calibration_requires_declared_provenance(self):
        world,frame=fixture('00_CO_ocean',48.,36.)
        proof=copy.deepcopy(world.map_calibration)
        proof.update(method='external_native_axis_calibration',source='synthetic unit-test axis pairs',
                     evidence_sha256='0'*64,axis_directions_verified=True)
        self.assertTrue(Adapter(ROOT).build_map(world,frame,metric_calibration=proof)['usable_for_local_navigation'])
        proof['axis_directions_verified']=False
        self.assertIsNone(Adapter(ROOT).build_map(world,frame,metric_calibration=proof)['public_map'])

    def static_fixture(self,name='00_CO_ocean',ratio=1.,margin=(0.,0.)):
        world,frame=fixture(name,ratio=ratio,margin=margin)
        frame['components']['global']['battleInfo'][0]['data']['battleType']='TrainingBattle'
        proof=StaticMapDimensions(ROOT).resolve(world.map_name,frame=frame)
        proof.update(method='static_map_current_frame_dimensions',map_key=world.map_calibration['map_key'])
        world.map_calibration=proof
        world.map_width_km,world.map_height_km=proof['width_km'],proof['height_km']
        return world,frame

    def test_same_frame_static_source_dimensions_and_inverse_crop_are_accepted(self):
        for ratio,margin,expected in ((1.,(0.,0.),36.),(2.,(.25,.25),18.)):
            with self.subTest(ratio=ratio):
                world,frame=self.static_fixture(ratio=ratio,margin=margin)
                result=module.build_public_navigation_map(ROOT,world,frame)
                self.assertTrue(result['usable_for_local_navigation'],result['report'])
                self.assertEqual((result['public_map']['widthKm'],result['public_map']['heightKm']),(expected,expected))
                self.assertEqual(result['report']['metric_calibration']['navigation_metric_source_validation'],
                                 'static_table_and_current_frame_crop_recomputed')
                self.assertFalse(result['report']['metric_independently_measured'])

    def test_static_proof_cannot_forge_dimensions_context_or_source(self):
        for change in ('frame','crop','nominal','hash','dimensions','scope','build'):
            with self.subTest(change=change):
                world,frame=self.static_fixture()
                proof=world.map_calibration
                if change=='frame':proof['context']['source_frame']-=1
                elif change=='crop':proof['drawRect']['x']+=.01
                elif change=='nominal':proof['nominal']['width_km']+=1
                elif change=='hash':proof['nominal']['settings']['sha256']='0'*64
                elif change=='dimensions':proof['width_km']=world.map_width_km=32.
                elif change=='scope':proof['scope']='nominal';proof['current_frame_crop_applied']=False
                else:proof['build']='1'
                result=module.build_public_navigation_map(ROOT,world,frame)
                self.assertIsNone(result['public_map'])
                self.assertFalse(result['usable_for_local_navigation'])

    def test_rectangular_static_source_keeps_each_axis_independent(self):
        from tests import test_static_map_dimensions as static_fixtures
        with tempfile.TemporaryDirectory(dir=ROOT/'output') as directory:
            root=Path(directory).resolve()
            self.assertTrue(root.is_relative_to((ROOT/'output').resolve()))
            static_fixtures.StaticMapDimensionsTests().fixture(root)
            source=ROOT/'assets/maps/13699633/15_NE_north'
            folder=root/'assets/maps/13699633/15_NE_north'
            for name in ('minimap.png','minimap_water.png','visualization-manifest.json'):
                shutil.copy2(source/name,folder/name)
            world,frame=fixture('15_NE_north')
            frame['components']['global']['battleInfo'][0]['data']['battleType']='TrainingBattle'
            proof=StaticMapDimensions(root).resolve(world.map_name,frame=frame)
            proof.update(method='static_map_current_frame_dimensions',map_key=world.map_calibration['map_key'])
            world.map_calibration=proof
            world.map_width_km,world.map_height_km=proof['width_km'],proof['height_km']
            result=module.build_public_navigation_map(root,world,frame)
            self.assertTrue(result['usable_for_local_navigation'],result['report'])
            self.assertEqual((result['public_map']['widthKm'],result['public_map']['heightKm']),(48.,42.))

    def owned_fixture(self):
        from tests import test_map_projection_calibration as projection_fixtures
        factory=projection_fixtures.MapProjectionCalibrationTests()
        f=factory.fixture(width=36.,height=36.)
        f.world.map_name='IDS_SPACES/00_CO_OCEAN';f.world.mode='TrainingBattle'
        f.world.ships[0].alive=True
        f.frame['components']['global']['battleInfo'][0]['data']['mapName']=f.world.map_name
        f.frame['components']['global'].update(minimap=[{'entity_id':99,'data':{}}],
            mapBorder=[{'entity_id':99,'data':{'ratio':1.,'relativeMargin':{'x':0.,'y':0.}}}])
        f.frame['utc']='2026-12-05 12:00:00.000000'
        calibrator=projection_fixtures.MapProjectionCalibrator('map-capture')
        for tick in (1,2,3):proof=factory.observe(calibrator,f,tick)
        self.assertTrue(proof['verified'])
        f.world.map_calibration=proof
        f.world.map_width_km,f.world.map_height_km=proof['width_km'],proof['height_km']
        return f.world,f.frame

    def test_verified_owned_projection_can_supply_map_dimensions(self):
        world,frame=self.owned_fixture()
        result=module.build_public_navigation_map(ROOT,world,frame)
        self.assertTrue(result['usable_for_local_navigation'],result['report'])
        self.assertTrue(result['report']['metric_independently_measured'])
        for mutation in ('unverified','capture','unit','duplicate_packets','future'):
            with self.subTest(mutation=mutation):
                w,f=copy.deepcopy(world),copy.deepcopy(frame);proof=w.map_calibration
                if mutation=='unverified':proof['verified']=False
                elif mutation=='capture':proof['capture_id']='another'
                elif mutation=='unit':proof['native_unit_km']*=1.1
                elif mutation=='duplicate_packets':proof['source_packets'][1]=copy.deepcopy(proof['source_packets'][0])
                else:proof['source_frame']=w.sequence+1
                self.assertIsNone(module.build_public_navigation_map(ROOT,w,f)['public_map'])

    def test_own_position_blocked_by_proxy_is_reported_without_deleting_land(self):
        world,frame=self.static_fixture('15_NE_north')
        normal=module.build_public_navigation_map(ROOT,world,frame)
        self.assertTrue(normal['usable_for_local_navigation'],normal['report'])
        circle=normal['public_map']['obstacles'][0]
        world.ships[0].map_xy=(circle['x']/world.map_width_km+.5,.5-circle['n']/world.map_height_km)
        blocked=module.build_public_navigation_map(ROOT,world,frame)
        self.assertFalse(blocked['usable_for_local_navigation'])
        self.assertIsNone(blocked['public_map'])
        self.assertIn('blocked by conservative projection',blocked['report']['reason'])
        self.assertEqual(blocked['report']['conservative_obstacles'],normal['public_map']['obstacles'])
        self.assertTrue(blocked['report']['coverage']['all_land_pixel_rectangles_covered'])


if __name__=='__main__':unittest.main()
