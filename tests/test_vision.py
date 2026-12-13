import copy
import unittest

from wows_autopilot.vision import character_mean_score, parse_port


def row(text, confidence=.99):
    return [{'text': text, 'confidence': confidence, 'center': [0, 0]}]


def panel(amount='3 240★'):
    return {'return_port': row('返回港口'), 'daily_panel': row('每日补给箱'),
            'daily_amount': row(amount), 'threshold_1': row('2 000'),
            'threshold_2': row('12 500'), 'threshold_3': row('37 000')}


class VisionParserTests(unittest.TestCase):
    def test_daily_total_and_goal_use_separate_fields(self):
        result = parse_port(panel())
        self.assertEqual(result['daily_xp'], 3240)
        self.assertEqual(result['daily_goal'], 37000)
        self.assertFalse(result['completion_verified'])

    def test_five_and_six_digit_total_not_truncated(self):
        for text, value in [('37 000☆', 37000), ('123,456★', 123456)]:
            result = parse_port(panel(text))
            self.assertEqual(result['daily_xp'], value)
            self.assertTrue(result['completion_verified'])

    def test_ocr_thousands_dot_is_allowed_but_decimal_is_not(self):
        self.assertEqual(parse_port(panel('3.240★'))['daily_xp'], 3240)
        self.assertIsNone(parse_port(panel('3.24★'))['daily_xp'])

    def test_next_box_not_mistaken_for_daily_target(self):
        regions = {'mode': row('非对称战斗'), 'ship': row('X施里芬'),
                   'port_daily': row('补给箱需要经验：9') + row('9260☆'),
                   'next_box_remaining': row('9 260')}
        result = parse_port(regions)
        self.assertEqual(result['next_box_remaining'], 9260)
        self.assertIsNone(result['daily_xp'])
        self.assertIsNone(result['daily_goal'])

    def test_partial_or_low_confidence_panel_cannot_complete(self):
        for name in ('daily_amount', 'threshold_1', 'threshold_2', 'threshold_3', 'return_port'):
            regions = panel('37 000')
            regions[name][0]['confidence'] = .5
            self.assertFalse(parse_port(regions)['completion_verified'], name)

    def test_unordered_or_duplicate_thresholds_rejected(self):
        regions = panel('37 000')
        regions['threshold_1'] = row('37 000')
        self.assertIsNone(parse_port(regions)['daily_goal'])

    def test_number_without_panel_anchors_is_not_daily_progress(self):
        regions = panel('37 000')
        regions.pop('daily_panel')
        self.assertFalse(parse_port(regions)['completion_verified'])

    def test_unrecognized_mode_or_ship_not_ready_port(self):
        for mode, ship in [('随机战斗', '施里芬'), ('非对称战斗', '克里姆林')]:
            self.assertEqual(parse_port({'mode': row(mode), 'ship': row(ship)})['phase'], 'unknown')

    def test_legacy_score_correction_is_length_dependent(self):
        self.assertAlmostEqual(character_mean_score('1234', .8), 1)
        self.assertEqual(character_mean_score('', .8), 0)


if __name__ == '__main__':
    unittest.main()
