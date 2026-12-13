import unittest
from wows_autopilot.map_catalog import parse_terrain_bounds,MapCatalog

class MapCatalogTests(unittest.TestCase):
    def test_rectangular_terrain_counts_do_not_become_battle_kilometres(self):
        r=parse_terrain_bounds('<space.settings><bounds minX="-10" maxX="9" minY="-8" maxY="7"/></space.settings>')
        self.assertEqual((r['chunk_count_x'],r['chunk_count_y']),(20,16))
        self.assertIsNone(r['battle_width_km']);self.assertFalse(r['battle_boundary_inferred'])

    def test_both_encodings_and_conflicting_values(self):
        r=parse_terrain_bounds('<s><bounds><minX>-8</minX><maxX>7</maxX><minY>-8</minY><maxY>7</maxY></bounds></s>')
        self.assertEqual(r['chunk_count_x'],16)
        with self.assertRaises(ValueError):parse_terrain_bounds('<s><bounds minX="-8"><minX>-9</minX><maxX>7</maxX><minY>-8</minY><maxY>7</maxY></bounds></s>')

    def test_training_metric_is_not_reused_for_asymmetric_scenario(self):
        c=MapCatalog({'build':'v','maps':{'spaces/north':{'variants':[{'scenario':'asymm','mode_parameter_id':123}],
                   'reference_metrics':[{'scenario':'domination','mode_parameter_id':0,'battle_type':'TrainingBattle','width_km':48,'height_km':48}]}}})
        self.assertIsNone(c.resolve('v','IDS_SPACES/NORTH','asymm',123)['metric'])
        self.assertIsNone(c.resolve('v','spaces/North','domination')['metric'])
        self.assertIsNone(c.resolve('v','spaces/North','domination',0,'RandomBattle')['metric'])
        self.assertEqual(c.resolve('v','spaces/North','domination',0,'TrainingBattle')['metric']['width_km'],48)
        with self.assertRaises(ValueError):c.resolve('new','spaces/North','domination')
