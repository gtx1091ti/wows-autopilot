import unittest
from pathlib import Path
from tools.build_tactical_catalog import extract

ROOT=Path(__file__).resolve().parents[1]


class TacticalCatalogTests(unittest.TestCase):
    def test_yamato_fact_binding_preserves_caliber_and_health(self):
        row=extract(ROOT/'assets/parameters/13699633/PJSB018_Yamato_1944.json')
        self.assertEqual(row['parameter_id'],4276041424)
        self.assertEqual(row['base_health'],97200.)
        ammo=[a for c in row['batteries']['artillery'] for m in c['mounts'] for a in m['ammo']]
        self.assertTrue(any(a['type']=='AP' and a['caliber_m']==.46 for a in ammo))
        self.assertFalse(row['expected_damage_modelled'])
        self.assertFalse(row['effective_loadout_known'])

    def test_shimakaze_torpedo_alternatives_are_not_silently_collapsed(self):
        row=extract(ROOT/'assets/parameters/13699633/PJSD012_Shimakaze_1943.json')
        self.assertEqual(len(row['batteries']['torpedoes']),3)
        self.assertTrue(row['torpedo_configuration_ambiguous'])
        self.assertTrue(all(c['base_range_km'] is None for c in row['batteries']['torpedoes']))

    def test_des_moines_different_component_name_is_resolved(self):
        row=extract(ROOT/'assets/parameters/13699633/PASC020_Des_Moines_1948.json')
        self.assertEqual(row['batteries']['artillery'][0]['component'],'A1_Artillery')
        self.assertEqual(row['batteries']['artillery'][0]['mounts'][0]['reload_s'],5.5)
        self.assertEqual(row['batteries']['torpedoes'],[])


if __name__=='__main__':unittest.main()
