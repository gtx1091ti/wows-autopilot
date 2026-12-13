import unittest
from wows_autopilot.minimap_conversion import inspect_length_samples

class MinimapConversionTests(unittest.TestCase):
    def samples(self,width):return [{'world_length_native':n,'minimap_length':n*.03/width} for n in (50,100,200)]

    def test_known_square_size_can_check_candidate_but_does_not_grant_trust(self):
        r=inspect_length_samples(self.samples(48),30,1,48,48)
        self.assertAlmostEqual(r['candidate_width_km'],48);self.assertTrue(r['matches_reference'])
        self.assertFalse(r['trusted_metric'])

    def test_pixel_outputs_do_not_match_normalized_world_reference(self):
        values=[dict(s,minimap_length=s['minimap_length']*600) for s in self.samples(48)]
        r=inspect_length_samples(values,30,1,48,48)
        self.assertFalse(r['matches_reference']);self.assertFalse(r['trusted_metric'])

    def test_rectangular_map_does_not_inherit_square_dimensions(self):
        r=inspect_length_samples(self.samples(48),30,1.5)
        self.assertEqual(r['state'],'non_square_semantics_unverified')

    def test_inconsistent_samples_are_rejected(self):
        values=self.samples(48);values[1]['minimap_length']*=2
        self.assertEqual(inspect_length_samples(values,30,1)['state'],'nonlinear_or_inconsistent_conversion')
