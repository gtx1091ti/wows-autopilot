import unittest

from wows_autopilot.operator_control import OperatorControl, TOGGLE_VK, indicator_state, layout, _Art, CANVAS


class FakeUser:
    def __init__(self):
        self.down = False
        self.foreground = 100

    def GetAsyncKeyState(self, vk):
        return -32768 if self.down and vk == TOGGLE_VK else 0

    def GetForegroundWindow(self):
        return self.foreground

    def IsWindow(self, hwnd):
        return False


class OperatorControlTest(unittest.TestCase):
    def setUp(self):
        self.user = FakeUser()
        self.control = OperatorControl(100, user=self.user, show_badge=False, clock=lambda: 1.0)

    def press(self):
        self.user.down = True
        changed = self.control.poll_hotkey()
        self.user.down = False
        self.control.poll_hotkey()
        return changed

    def test_hotkey_toggles_once_per_press(self):
        self.assertFalse(self.control.manual)
        self.user.down = True
        self.assertTrue(self.control.poll_hotkey())
        self.assertFalse(self.control.poll_hotkey())  # held key: no repeat
        self.user.down = False
        self.control.poll_hotkey()
        self.assertTrue(self.control.manual)
        self.assertTrue(self.press())
        self.assertFalse(self.control.manual)
        self.assertEqual([h['source'] for h in self.control.receipt()['toggles']], ['hotkey', 'hotkey'])

    def test_hotkey_ignored_when_another_window_has_focus(self):
        self.user.foreground = 555
        self.assertFalse(self.press())
        self.assertFalse(self.control.manual)

    def test_badge_click_toggles(self):
        self.control.toggle('badge_click')
        self.assertTrue(self.control.manual)
        self.assertEqual(self.control.receipt()['toggles'][-1]['source'], 'badge_click')

    def test_without_badge_the_hotkey_thread_runs_and_closes(self):
        self.control.start()
        self.control.close()
        self.assertFalse(self.control._thread.is_alive())


    def test_badge_skipped_without_a_real_game_window(self):
        control = OperatorControl(100, user=self.user, show_badge=True).start()
        control.close()
        self.assertEqual(control.badge_state, 'no_game_window')


    def test_badge_click_only_while_icon_is_visible(self):
        self.control._click()
        self.assertFalse(self.control.manual)
        self.control._icon_visible = True
        self.control._click()
        self.assertTrue(self.control.manual)


class IndicatorArtTest(unittest.TestCase):
    def test_client_animation_end_states(self):
        start = indicator_state(True, 0, 0)
        self.assertEqual((start['alpha'], start['scale'], start['hotkey_alpha']), (0, 2, 0))
        shown = indicator_state(True, 0, .35)
        self.assertEqual((shown['alpha'], shown['scale'], shown['hotkey_alpha']), (1, 1, 1))
        self.assertTrue(shown['settled'])
        gone = indicator_state(False, 0, .5)
        self.assertEqual((gone['alpha'], gone['scale'], gone['hotkey_alpha']), (0, 2, 0))
        middle = indicator_state(False, 0, .25)
        self.assertGreater(middle['alpha'], 0)
        self.assertFalse(middle['settled'])

    def test_layout_leaves_the_p_indicator_slot_free(self):
        geometry = layout(1080)
        # Weapon panel at 704; P indicator 26 px wide plus 15 px margin on each side.
        self.assertEqual(geometry['icon_right'], 704-26-15-15)
        self.assertEqual((geometry['slot_top'], geometry['slot_bottom']), (992, 1052))
        self.assertAlmostEqual(layout(1440)['icon_right'], (704-56)*4/3)

    def test_frame_renders_icon_and_hotkey(self):
        art = _Art()
        frame = art.frame(indicator_state(True, 0, 1))
        self.assertEqual(frame.size, CANVAS)
        alpha = frame.getchannel('A')
        self.assertGreater(alpha.getbbox()[3], 75+30)  # hotkey sits under the 60 px slot
        empty = art.frame(indicator_state(False, 0, 1))
        self.assertIsNone(empty.getchannel('A').getbbox())


if __name__ == '__main__':
    unittest.main()
