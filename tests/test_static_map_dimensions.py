import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from wows_autopilot.static_map_dimensions import (
    StaticMapDimensions, build_static_map_dimensions, nominal_dimensions_from_settings)

ROOT = Path(__file__).resolve().parents[1]
BUILD = '13699633'


class StaticMapDimensionsTests(unittest.TestCase):
    def frame(self, name='IDS_SPACES/15_NE_NORTH', ratio=1., x=0., y=0.):
        return {'game_version':'15,11,0,'+BUILD,'session':'s','battle_serial':3,'sequence':8,'game_clock':10.,
            'components':{'global':{'battleInfo':[{'data':{'mapName':name,'scenario':'asymm_2point_coop',
                'battleType':'AsymCoopBattle','modeParameterId':4266503088}}],
                'minimap':[{'entity_id':55,'data':{}}],
                'mapBorder':[{'entity_id':55,'data':{'ratio':ratio,'relativeMargin':{'x':x,'y':y}}}]}}}

    def fixture(self, root, payload=b'<space><bounds minX="-10" maxX="9" minY="-9" maxY="8"/></space>'):
        base = root/'assets/maps'/BUILD
        folder = base/'15_NE_north'
        folder.mkdir(parents=True)
        (folder/'space.settings').write_bytes(payload)
        (root/'output').mkdir()
        (root/'output/map-catalog.json').write_text(json.dumps({'build':BUILD,'maps':{'spaces/15_ne_north':{
            'resource_space':'spaces/15_NE_north','variants':[],
            'terrain':{'sha256':hashlib.sha256(payload).hexdigest()}}}}))
        source = json.loads((ROOT/'assets/maps'/BUILD/'visualization-ui-bindings.json').read_text())
        for record in source['resources']:
            destination = root/record['relative_path'];destination.parent.mkdir(parents=True,exist_ok=True)
            destination.write_bytes((ROOT/record['relative_path']).read_bytes())
        (base/'visualization-ui-bindings.json').write_text(json.dumps(source))
        table = build_static_map_dimensions(root)
        (base/'static-map-dimensions.json').write_text(json.dumps(table))
        return table

    def test_all_surface_maps_have_preloaded_nominal_dimensions(self):
        loader = StaticMapDimensions(ROOT)
        catalog=json.loads((ROOT/'output/map-catalog.json').read_bytes())
        self.assertEqual(set(loader.data['maps']),set(catalog['maps']))
        self.assertEqual(len(loader.data['maps']),40)
        additional={'01_solomon_islands':30.,'04_archipelago':30.,'10_ne_big_race':30.,
                    '33_new_tierra':24.,'34_oc_islands':24.,'37_ridge':48.,
                    '55_seychelles':48.,'56_angelwings':48.,'58_ridgenew':48.}
        for name,width in additional.items():
            self.assertEqual(loader.resolve(name)['width_km'],width)
            self.assertEqual(catalog['maps']['spaces/'+name]['variants'],[])
        for key in loader.data['maps']:
            with self.subTest(key=key):
                result = loader.resolve(key)
                self.assertEqual(result['scope'],'nominal')
                self.assertIn(result['width_km'],(24.,30.,36.,42.,48.))
                self.assertGreater(result['height_km'],0)
                self.assertFalse(result['independently_measured'])
                self.assertTrue(result['origin']['requires_owned_projection_crosscheck'])
        self.assertEqual(loader.resolve('00_CO_ocean')['width_km'],36.)
        self.assertEqual(loader.resolve('15_NE_north')['width_km'],48.)
        self.assertEqual(loader.resolve('17_NA_fault_line')['width_km'],42.)

    def test_generation_is_deterministic_and_matches_checked_in_table(self):
        self.assertEqual(build_static_map_dimensions(ROOT),StaticMapDimensions(ROOT).data)

    def test_axes_remain_independent_including_ratio_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.fixture(root)
            result=StaticMapDimensions(root).resolve('15_NE_north',self.frame())
            self.assertEqual((result['width_km'],result['height_km']),(48.,42.))
            self.assertEqual(result['crop_kind'],'identity')
            self.assertFalse(result['ui_ratio_used_for_aspect'])

    def test_centered_half_size_crop_uses_inverse_scale(self):
        result=StaticMapDimensions(ROOT).resolve('15_NE_north',self.frame(ratio=2.,x=.25,y=.25))
        self.assertEqual(result['scope'],'current_frame')
        self.assertEqual((result['width_km'],result['height_km']),(24.,24.))
        self.assertEqual(result['bounds_native'],{'xmin':-400.,'xmax':400.,'zmin':-400.,'zmax':400.})
        self.assertEqual(result['context']['scenario'],'asymm_2point_coop')
        self.assertEqual(result['context']['source_frame'],8)

    def test_shifted_rectangular_crop_preserves_north_up_origin(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.fixture(root)
            result=StaticMapDimensions(root).resolve('15_NE_north',self.frame(ratio=2.,x=.125,y=.25))
            self.assertEqual((result['width_km'],result['height_km']),(24.,21.))
            self.assertEqual(result['bounds_native'],{'xmin':-600.,'xmax':200.,'zmin':-350.,'zmax':350.})
            self.assertEqual((result['origin']['native_x'],result['origin']['native_z']),(-600.,350.))

    def test_current_crop_roundtrips_all_four_minimap_corners(self):
        result=StaticMapDimensions(ROOT).resolve('15_NE_north',self.frame(ratio=1.25,x=.1,y=.2))
        n=result['nominal'];b=result['bounds_native'];r=result['drawRect']
        for u,v in ((0.,0.),(0.,1.),(1.,0.),(1.,1.)):
            native_x=b['xmin']+u*result['width_native']
            native_z=b['zmax']-v*result['height_native']
            q=(native_x-n['bounds_native']['xmin'])/n['width_native']
            s=(n['bounds_native']['zmax']-native_z)/n['height_native']
            self.assertAlmostEqual(r['x']+r['width']*q,u)
            self.assertAlmostEqual(r['y']+r['height']*s,v)

    def test_wrong_map_build_entity_or_missing_margin_retains_nominal_only(self):
        loader=StaticMapDimensions(ROOT)
        for mutation in ('map','build','entity','margin','ratio'):
            frame=self.frame();groups=frame['components']['global']
            if mutation=='map':groups['battleInfo'][0]['data']['mapName']='IDS_SPACES/00_CO_OCEAN'
            elif mutation=='build':frame['game_version']='15,11,0,99999'
            elif mutation=='entity':groups['minimap'][0]['entity_id']=56
            elif mutation=='margin':groups['mapBorder'][0]['data'].pop('relativeMargin')
            else:groups['mapBorder'][0]['data']['ratio']=float('nan')
            with self.subTest(mutation=mutation):
                result=loader.resolve('15_NE_north',frame)
                self.assertEqual(result['scope'],'nominal')
                self.assertEqual(result['width_km'],48.)
                self.assertFalse(result['current_frame_crop_applied'])

    def test_supplied_stale_draw_rect_never_reuses_previous_mode_crop(self):
        loader=StaticMapDimensions(ROOT);frame=self.frame(ratio=2,x=.25,y=.25)
        old=loader.resolve('15_NE_north',frame)['drawRect']
        frame['sequence']+=1
        result=loader.resolve('15_NE_north',frame,draw_rect=old)
        self.assertEqual(result['scope'],'nominal')
        self.assertEqual(result['current_frame_unavailable_reason'],'supplied_draw_rect_not_bound_to_same_frame')
        fresh=loader.resolve('15_NE_north',frame)
        self.assertEqual(loader.resolve('15_NE_north',frame,draw_rect=fresh['drawRect'])['width_km'],24.)

    def test_forged_draw_rect_values_not_accepted_even_with_current_sequence(self):
        loader=StaticMapDimensions(ROOT);frame=self.frame()
        rect=copy.deepcopy(loader.resolve('15_NE_north',frame)['drawRect']);rect['width']=2
        self.assertEqual(loader.resolve('15_NE_north',frame,draw_rect=rect)['scope'],'nominal')

    def test_explicit_chunk_size_and_both_encodings(self):
        result=nominal_dimensions_from_settings(b'<space><bounds minX="-8" maxX="7" minY="-6" maxY="5"/>'
            b'<terrain><chunkSize>50</chunkSize></terrain></space>')
        self.assertEqual((result['width_km'],result['height_km']),(18.,12.))
        self.assertTrue(result['chunk_size_explicit'])
        for payload in (b'<space><bounds minX="0" maxX="3" minY="0" maxY="4"/></space>',
                b'<space><bounds minX="-8" maxX="7" minY="-8" maxY="7"/><chunkSize>nan</chunkSize></space>'):
            with self.assertRaises(ValueError):nominal_dimensions_from_settings(payload)

    def test_static_source_or_table_tamper_is_rejected(self):
        for mutation in ('settings','dimensions','path'):
            with self.subTest(mutation=mutation),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);table=self.fixture(root);base=root/'assets/maps'/BUILD
                if mutation=='settings':(base/'15_NE_north/space.settings').write_bytes(b'changed')
                elif mutation=='dimensions':table['maps']['spaces/15_ne_north']['width_km']=99.
                else:table['maps']['spaces/15_ne_north']['settings']['relative_path']='../outside.settings'
                (base/'static-map-dimensions.json').write_text(json.dumps(table))
                with self.assertRaises(ValueError):StaticMapDimensions(root).resolve('15_NE_north')

    def test_unknown_map_is_distinct_from_known_nominal_and_path_is_rejected(self):
        loader=StaticMapDimensions(ROOT)
        self.assertEqual(loader.resolve('99_unknown')['state'],'unknown_map')
        with self.assertRaises(ValueError):loader.resolve('../secret')


if __name__=='__main__':unittest.main()
