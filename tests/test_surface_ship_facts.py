import copy
import json
from pathlib import Path
import unittest

from wows_autopilot.surface_ship_facts import load_surface_catalog, merge_surface_catalogs, coarse_ship_spec, surface_weapon_summary

ROOT=Path(__file__).resolve().parents[1]


class SurfaceShipFactsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.detailed=json.loads((ROOT/'output/tactical-ship-catalog.json').read_text(encoding='utf-8'))
        cls.expanded=json.loads((ROOT/'output/live-expanded-ship-catalog.json').read_text(encoding='utf-8'))

    def test_detailed_four_keep_exact_priority_over_expanded_rows(self):
        expanded=copy.deepcopy(self.expanded)
        identity=next(iter(self.detailed['ships']))
        expanded['ships'][identity]['base_speed_knots']=999
        merged=merge_surface_catalogs(self.detailed,expanded)
        self.assertEqual(len(merged['ships']),1186)
        for key,fact in self.detailed['ships'].items():self.assertEqual(merged['ships'][key],fact)

    def test_catalog_binding_rejects_wrong_build_id_or_submarine(self):
        for change in ('build','id','kind'):
            other=copy.deepcopy(self.expanded)
            key=next(iter(other['ships']))
            if change=='build':other['build']='other'
            elif change=='id':other['ships'][key]['parameter_id']=1
            else:other['ships'][key]['kind']='Submarine'
            with self.assertRaises(ValueError):merge_surface_catalogs(self.detailed,other)

    def test_loaded_catalog_reports_provenance_without_claiming_runtime_connection(self):
        result=load_surface_catalog(ROOT)
        self.assertEqual(len(result['ships']),1186)
        self.assertEqual(len(result['catalog_source_hashes']),2)
        self.assertFalse(result['runtime_connected_by_this_helper'])

    def test_carrier_has_no_fabricated_main_gun_and_no_empty_max(self):
        fact=next(f for f in self.expanded['ships'].values() if f['kind']=='AirCarrier' and not f['batteries']['artillery'])
        result=surface_weapon_summary(fact)
        self.assertFalse(result['has_main_battery'])
        self.assertIsNone(result['main_base_range_km'])
        self.assertIsNone(result['maximum_main_caliber_mm'])
        self.assertFalse(result['aircraft_threat_modelled'])
        json.dumps(result,allow_nan=False)

    def test_multihull_uses_coherent_nominal_variant_and_keeps_bounds(self):
        fact=copy.deepcopy(next(f for f in self.expanded['ships'].values() if len(f['hull_variants'])>1))
        fact['hull_variants']=[{'component':'A','health':10000,'length_m':100.,'deck_height_m':4.},
                               {'component':'B','health':12000,'length_m':110.,'deck_height_m':5.}]
        before=copy.deepcopy(fact);spec=coarse_ship_spec(fact);meta=spec['provenance']
        self.assertEqual((spec['dimensions'].length,spec['dimensions'].deck_height),(110.,5.))
        self.assertEqual(meta['selected_nominal_hull_component'],'B')
        self.assertEqual(meta['length_range_m'],[100.,110.])
        self.assertFalse(meta['effective_loadout_known'])
        self.assertFalse(meta['armor_mesh_available']);self.assertFalse(meta['armor_angle_check_available'])
        self.assertEqual(fact,before)

    def test_no_default_hull_is_invented_if_dimensions_missing(self):
        fact=copy.deepcopy(next(iter(self.expanded['ships'].values())))
        fact['hull_variants']=[{'component':'A','health':10000,'length_m':None,'deck_height_m':4.}]
        with self.assertRaisesRegex(ValueError,'dimension-complete'):coarse_ship_spec(fact)

    def test_special_fast_ship_is_not_silently_clipped_into_existing_motion_envelope(self):
        fact=next(f for f in self.expanded['ships'].values() if f['base_speed_knots']>70)
        spec=coarse_ship_spec(fact)
        self.assertGreater(spec['max_speed_knots'],70)
        self.assertFalse(spec['provenance']['motion_estimator_supported'])
        self.assertFalse(spec['provenance']['speed_bound_clipped'])

    def test_all_extracted_surface_hulls_have_explicit_coarse_geometry(self):
        for key,fact in self.expanded['ships'].items():
            spec=coarse_ship_spec(fact)
            self.assertEqual(spec['dimensions'].parameter_id,int(key))
            self.assertGreater(spec['dimensions'].deck_height,spec['dimensions'].waterline_height)
            self.assertFalse(spec['provenance']['weapon_release_authorized'])


if __name__=='__main__':unittest.main()
