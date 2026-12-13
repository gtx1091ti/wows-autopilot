import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from wows_autopilot.map_visualization import MapVisualizationAssets, map_key, png_size

ROOT=Path(__file__).resolve().parents[1]


class MapVisualizationTests(unittest.TestCase):
    def frame(self, ratio=1.25, x=.1, y=.2):
        return {'game_version':'15,11,0,13699633','session':'s','battle_serial':1,'sequence':8,
            'components':{'global':{'battleInfo':[{'data':{'mapName':'IDS_SPACES/15_NE_NORTH'}}],
                'minimap':[{'entity_id':55,'data':{}}],
                'mapBorder':[{'entity_id':55,'data':{'ratio':ratio,'relativeMargin':{'x':x,'y':y}}}]}}}

    def test_real_maps_resolve_case_insensitively_without_invented_spawns(self):
        loader=MapVisualizationAssets(ROOT)
        for name in ('IDS_SPACES/00_CO_OCEAN','spaces/15_NE_north','54_Faroe'):
            result=loader.resolve(name)
            self.assertEqual(result['state'],'map_assets_available')
            self.assertIsNotNone(result['asset']['minimap'])
            self.assertFalse(result['spawns']['available'])
            self.assertEqual(result['spawns']['points'],[])
            self.assertFalse(result['grid_world_transform_verified'])

    def test_raw_background_is_scaled_and_offset_by_same_frame_border(self):
        result=MapVisualizationAssets(ROOT).resolve('15_NE_north',frame=self.frame())
        rectangle=result['drawRect']
        self.assertTrue(rectangle['available'])
        self.assertEqual((rectangle['x'],rectangle['y'],rectangle['width'],rectangle['height']),(-.125,-.25,1.25,1.25))
        self.assertFalse(rectangle['ratio_is_metric_aspect_ratio'])
        self.assertEqual(len(rectangle['ui_formula_source_hashes']),2)

    def test_missing_foreign_or_ambiguous_transform_does_not_guess_identity(self):
        loader=MapVisualizationAssets(ROOT)
        self.assertFalse(loader.resolve('15_NE_north')['drawRect']['available'])
        for mutation in ('different_map','missing_margin','different_entity','duplicate'):
            f=self.frame();g=f['components']['global']
            if mutation=='different_map':g['battleInfo'][0]['data']['mapName']='IDS_SPACES/00_CO_OCEAN'
            elif mutation=='missing_margin':g['mapBorder'][0]['data'].pop('relativeMargin')
            elif mutation=='different_entity':g['mapBorder'][0]['entity_id']=56
            else:g['mapBorder'].append(copy.deepcopy(g['mapBorder'][0]))
            self.assertFalse(loader.resolve('15_NE_north',frame=f)['drawRect']['available'])

    def test_metric_reference_does_not_leak_between_scenarios(self):
        loader=MapVisualizationAssets(ROOT)
        north=loader.resolve('15_NE_north',scenario='domination_3point',battle_type='TrainingBattle',mode_parameter_id=0)
        ocean=loader.resolve('00_CO_ocean',scenario='domination_3point',battle_type='TrainingBattle',mode_parameter_id=0)
        self.assertAlmostEqual(north['metric']['width_km'],48.,places=3)
        self.assertAlmostEqual(ocean['metric']['width_km'],36.,places=2)
        self.assertIsNone(loader.resolve('15_NE_north',scenario='asymm_3point_coop',battle_type='TrainingBattle',mode_parameter_id=0)['metric'])
        self.assertIsNone(loader.resolve('15_NE_north',frame=self.frame(ratio=1))['metric'])

    def test_actual_png_dimensions_and_hash_are_verified(self):
        result=MapVisualizationAssets(ROOT).resolve('15_NE_north')
        record=result['asset']['minimap'];payload=Path(record['path']).read_bytes()
        self.assertEqual(png_size(payload),(record['width_px'],record['height_px']))
        self.assertEqual(hashlib.sha256(payload).hexdigest(),record['sha256'])
        self.assertIsNotNone(result['terrain']['decoded_grid'])

    def test_unknown_map_and_bad_paths_fail_without_other_asset_fallback(self):
        loader=MapVisualizationAssets(ROOT)
        result=loader.resolve('99_unknown')
        self.assertEqual(result['state'],'map_assets_unavailable')
        self.assertIsNone(result['asset']['minimap'])
        for value in ('../00_CO_ocean','spaces/../../secret','C:/Windows/a','spaces/a/b',None):
            with self.subTest(value=value),self.assertRaises(ValueError):map_key(value)

    def test_tampered_image_is_rejected_not_served(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);folder=root/'assets/maps/13699633/00_CO_ocean';folder.mkdir(parents=True)
            (folder/'minimap.png').write_bytes(b'not an image')
            (folder/'visualization-manifest.json').write_text(json.dumps({'build':'13699633','space':'00_CO_ocean',
                'resources':{'minimap.png':{'bytes':12,'sha256':'wrong'}}}))
            with self.assertRaisesRegex(ValueError,'hash/length'):
                MapVisualizationAssets(root).resolve('00_CO_ocean')


if __name__=='__main__':unittest.main()
