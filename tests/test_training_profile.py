import copy
from dataclasses import FrozenInstanceError
import unittest

from wows_autopilot.training_profile import (
    SHORT, FULL, capture_caps, resolve_training_profile, training_profile_limits, validate_profile_capture)


class TrainingProfileTests(unittest.TestCase):
    def test_default_short_input_ceilings_are_unchanged(self):
        caps = resolve_training_profile()
        self.assertEqual(caps.name, SHORT)
        self.assertEqual((caps.max_duration_seconds, caps.max_navigation_inputs,
                          caps.max_fire_events, caps.max_physical_clicks), (180, 180, 8, 8))
        self.assertEqual(training_profile_limits()['max_clicks'], 8)

    def test_legacy_capture_purpose_ceilings_remain_exact(self):
        for purpose, expected in ((None, (90, 180)), ('field_capture', (90, 180)),
                                  ('static_aim_lab', (300, 600)), ('moving_aim_lab', (300, 600))):
            caps = capture_caps(purpose)
            self.assertEqual((caps.max_wall_seconds, caps.max_samples), expected)
            self.assertEqual(resolve_training_profile(capture_purpose=purpose).name, SHORT)

    def test_full_profile_requires_explicit_matching_capture_purpose(self):
        caps = resolve_training_profile(FULL, capture_purpose=FULL)
        self.assertEqual((caps.max_duration_seconds, caps.max_navigation_inputs,
                          caps.max_fire_events, caps.max_clicks), (600, 600, 20, 40))
        self.assertEqual((capture_caps(FULL).max_wall_seconds, capture_caps(FULL).max_samples), (900, 1800))
        for profile, purpose in ((None, FULL), (SHORT, FULL), (FULL, None),
                                  (FULL, 'moving_aim_lab'), (FULL, 'static_aim_lab'), (FULL, 'field_capture')):
            with self.subTest(profile=profile, purpose=purpose), self.assertRaises(ValueError):
                resolve_training_profile(profile, capture_purpose=purpose)

    def test_unknown_or_wrongly_typed_names_are_rejected(self):
        for profile in ('full', 'full_battle', 'short_training', '', 1, True, {}, []):
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                training_profile_limits(profile)
        for purpose in ('unknown', '', True, {}, []):
            with self.subTest(purpose=purpose), self.assertRaises(ValueError):
                capture_caps(purpose)

    def test_profile_ceilings_cannot_be_mutated_by_consumers(self):
        caps = resolve_training_profile(FULL, capture_purpose=FULL)
        with self.assertRaises(FrozenInstanceError):
            caps.max_duration_seconds = 99999
        values = training_profile_limits(FULL)
        values['max_duration_seconds'] = 99999
        self.assertEqual(training_profile_limits(FULL)['max_duration_seconds'], 600)

    def test_actual_capture_limits_bind_profile_without_borrowing_old_purpose(self):
        limits = {'id': 'new-full', 'purpose': FULL, 'wall_seconds': 900, 'samples': 1800}
        before = copy.deepcopy(limits)
        self.assertEqual(validate_profile_capture(FULL, limits).name, FULL)
        self.assertEqual(limits, before)
        for profile, purpose in ((None, FULL), (FULL, 'moving_aim_lab')):
            bad = dict(limits, purpose=purpose)
            with self.assertRaises(ValueError):
                validate_profile_capture(profile, bad)

    def test_capture_quota_types_and_boundaries_are_strict(self):
        limits = {'id': 'full', 'purpose': FULL, 'wall_seconds': 900, 'samples': 1800}
        for field, value in (('id', ''), ('id', 'x'*81), ('wall_seconds', 900.01),
                             ('wall_seconds', True), ('wall_seconds', float('nan')),
                             ('samples', 1801), ('samples', 1800.), ('samples', True),
                             ('start_when', 'forever'), ('wait_wall_seconds', 301)):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                validate_profile_capture(FULL, dict(limits, **{field: value}))
        with self.assertRaises(ValueError):
            validate_profile_capture(None, {'id': 'old-field', 'wall_seconds': 91, 'samples': 180})
        with self.assertRaises(ValueError):
            validate_profile_capture(None, {'id': 'old-lab', 'purpose': 'moving_aim_lab', 'wall_seconds': 301, 'samples': 600})
        with self.assertRaises(ValueError):
            validate_profile_capture(None, {'id': 'old-field', 'purpose': None, 'wall_seconds': 90, 'samples': 180})


if __name__ == '__main__':
    unittest.main()
