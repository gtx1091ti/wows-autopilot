"""Only explicit pre-send vetoes preserve a separate recovery input owner."""
import unittest
from types import SimpleNamespace as NS

from tests import test_windows_input as fixtures
from wows_autopilot.windows_input import BoundedInput, InputPreconditionRejected, Win32Backend, WindowBinding


class InputPreconditionRejectionTests(unittest.TestCase):
    def fixture(self):
        clock, backend = fixtures.Clock(), fixtures.FakeBackend()
        return BoundedInput(backend, lambda: clock.now, clock.sleep), backend, clock

    def test_explicit_veto_is_a_value_error_and_inserts_nothing(self):
        raw, backend, _ = self.fixture()
        receipt = {}
        def veto():
            raise InputPreconditionRejected('weapon observation expired')
        with self.assertRaises(ValueError):
            raw.click_with_progress(before_press=veto, progress=receipt)
        self.assertEqual(backend.events, [])
        self.assertEqual(receipt['mouse_down_attempts'], 0)
        self.assertFalse(raw.cancel.is_set())
        self.assertEqual(raw.held, [])
        self.assertFalse(raw.lock.locked())

    def test_second_press_veto_keeps_first_receipt_and_allows_separate_recovery(self):
        raw, backend, clock = self.fixture()
        receipt = {}
        def veto():
            if clock.now > .06:
                raise InputPreconditionRejected('weapon observation expired')
        with self.assertRaisesRegex(InputPreconditionRejected, 'expired'):
            raw.double_click(before_press=veto, progress=receipt)
        self.assertEqual(backend.events, [('mouse_down', 'left'), ('mouse_up', 'left')])
        self.assertEqual(receipt['mouse_down_attempts'], 1)
        self.assertEqual(receipt['completed_clicks'], 1)
        self.assertFalse(receipt['sequence_complete'])
        self.assertFalse(receipt['transport_outcome_unverified'])
        self.assertFalse(raw.cancel.is_set())
        self.assertEqual(raw.held, [])
        # This is a new explicitly requested action, never a retry of the shot.
        raw.key_pulse('s')
        self.assertEqual(backend.events[-2:], [('key_down', 's'), ('key_up', 's')])
        self.assertEqual(sum(e[0]=='mouse_down' for e in backend.events), 1)

    def test_plain_value_error_and_runtime_error_still_latch_cancel(self):
        for error_type in (ValueError, RuntimeError):
            with self.subTest(error_type=error_type):
                raw, backend, clock = self.fixture()
                def veto():
                    if clock.now > .06:
                        raise error_type('unclassified failure')
                with self.assertRaises(error_type):
                    raw.double_click(before_press=veto)
                self.assertTrue(raw.cancel.is_set())
                self.assertEqual(raw.held, [])
                with self.assertRaisesRegex(RuntimeError, 'input stopped'):
                    raw.key_pulse('s')
                self.assertEqual(sum(e[0]=='mouse_down' for e in backend.events), 1)

    def test_focus_failure_before_second_press_remains_latched_after_focus_returns(self):
        raw, backend, clock = self.fixture()
        clock.callback = lambda: setattr(backend, 'focused', clock.now < .05)
        with self.assertRaisesRegex(RuntimeError, 'focus lost'):
            raw.double_click()
        backend.focused = True
        self.assertTrue(raw.cancel.is_set())
        with self.assertRaisesRegex(RuntimeError, 'input stopped'):
            raw.check()
        self.assertEqual(raw.held, [])

    def test_user_stop_followed_by_typed_veto_is_not_cleared(self):
        raw, backend, _ = self.fixture()
        def stop_and_veto():
            raw.stop()
            raise InputPreconditionRejected('caller noticed stop')
        with self.assertRaises(InputPreconditionRejected):
            raw.click(before_press=stop_and_veto)
        self.assertTrue(raw.cancel.is_set())
        self.assertEqual(backend.events, [])

    def test_typed_backend_transport_exception_is_not_a_recoverable_precondition(self):
        raw, backend, _ = self.fixture()
        original = backend.send
        def send(event, *args):
            original(event, *args)
            if event == 'mouse_down':
                raise InputPreconditionRejected('misclassified backend transport failure')
        backend.send = send
        receipt = {}
        with self.assertRaises(InputPreconditionRejected):
            raw.click_with_progress(progress=receipt)
        self.assertTrue(raw.cancel.is_set())
        self.assertTrue(receipt['transport_outcome_unverified'])
        self.assertEqual(raw.held, [])
        self.assertEqual(backend.events[-1], ('mouse_up', 'left'))

    def test_typed_focus_check_exception_still_hard_stops(self):
        raw, backend, _ = self.fixture()
        def check():
            raise InputPreconditionRejected('backend identity cannot be established')
        backend.assert_target = check
        with self.assertRaises(InputPreconditionRejected):
            raw.click()
        self.assertTrue(raw.cancel.is_set())
        self.assertEqual(backend.events, [])

    def test_modifier_is_released_after_explicit_veto(self):
        raw, backend, _ = self.fixture()
        def veto():
            raise InputPreconditionRejected('target lease ended')
        with self.assertRaises(InputPreconditionRejected):
            raw.click(ctrl=True, before_press=veto)
        self.assertEqual(backend.events, [('key_down', 'ctrl'), ('key_up', 'ctrl')])
        self.assertFalse(raw.cancel.is_set())
        self.assertEqual(raw.held, [])

    def test_cleanup_failure_overrides_expected_veto_and_hard_stops(self):
        raw, backend, _ = self.fixture()
        backend.fail_event = 'key_up'
        def veto():
            raise InputPreconditionRejected('target lease ended')
        with self.assertRaisesRegex(RuntimeError, 'release failed'):
            raw.click(ctrl=True, before_press=veto)
        self.assertTrue(raw.cancel.is_set())
        self.assertEqual(raw.held, [])

    def test_callback_returning_after_stop_or_focus_loss_cannot_insert_down(self):
        for kind in ('stop', 'focus'):
            with self.subTest(kind=kind):
                raw, backend, _ = self.fixture()
                def callback():
                    if kind == 'stop':
                        raw.stop()
                    else:
                        backend.focused = False
                with self.assertRaises(RuntimeError):
                    raw.click(before_press=callback)
                self.assertEqual(backend.events, [])
                self.assertTrue(raw.cancel.is_set())
                self.assertEqual(raw.held, [])

    def test_second_callback_returning_after_stop_preserves_only_first_click(self):
        raw, backend, clock = self.fixture()
        receipt = {}
        def callback():
            if clock.now > .06:
                raw.stop()
        with self.assertRaisesRegex(RuntimeError, 'input stopped'):
            raw.double_click(before_press=callback, progress=receipt)
        self.assertEqual(backend.events, [('mouse_down', 'left'), ('mouse_up', 'left')])
        self.assertEqual(receipt['mouse_downs_confirmed'], 1)
        self.assertTrue(raw.cancel.is_set())

    def native_shape_backend(self, stop_on_escape, pressed):
        # No DLLs loaded: exercise the actual assert_target method with fake
        # API objects and pointer writes, not the native constructor/backend.
        backend = Win32Backend.__new__(Win32Backend)
        backend.binding = WindowBinding(123, 456, 'D:/Games/WorldOfWarships64.exe', 1920, 1080)
        backend.stop_on_escape = stop_on_escape
        def pid(hwnd, pointer):
            pointer._obj.value = 456
            return 1
        def executable(handle, flags, buffer, length):
            buffer.value = backend.binding.executable
            return 1
        def rectangle(hwnd, pointer):
            pointer._obj.right, pointer._obj.bottom = 1920, 1080
            return 1
        backend.user = NS(IsWindow=lambda _: True, IsWindowVisible=lambda _: True,
            IsIconic=lambda _: False, GetForegroundWindow=lambda: 123,
            GetAsyncKeyState=lambda key: 0x8000 if key in pressed else 0,
            GetWindowThreadProcessId=pid, GetClientRect=rectangle)
        backend.kernel = NS(OpenProcess=lambda *a: 1, QueryFullProcessImageNameW=executable,
                            CloseHandle=lambda _: 1)
        return backend

    def test_opted_in_native_escape_is_checked_and_latched_like_f12(self):
        for key in (0x1B, 0x7B):
            with self.subTest(key=key):
                pressed = {key}
                backend = self.native_shape_backend(True, pressed)
                raw = BoundedInput(backend)
                with self.assertRaisesRegex(RuntimeError, 'emergency stop'):
                    raw.check()
                pressed.clear()
                with self.assertRaisesRegex(RuntimeError, 'input stopped'):
                    raw.check()
                self.assertTrue(raw.cancel.is_set())

    def test_escape_between_clicks_prevents_second_down_in_opted_in_owner(self):
        clock, pressed = fixtures.Clock(), set()
        backend = self.native_shape_backend(True, pressed)
        sent = []
        backend.send = lambda event, *values: sent.append((event, *values))
        raw = BoundedInput(backend, lambda: clock.now, clock.sleep)
        clock.callback = lambda: pressed.add(0x1B) if clock.now >= .05 else None
        receipt = {}
        with self.assertRaisesRegex(RuntimeError, 'Escape emergency stop'):
            raw.double_click(progress=receipt)
        self.assertEqual(sent, [('mouse_down', 'left'), ('mouse_up', 'left')])
        self.assertEqual(receipt['mouse_downs_confirmed'], 1)
        self.assertTrue(raw.cancel.is_set())
        self.assertEqual(raw.held, [])

    def test_menu_escape_is_preserved_but_autonomous_owner_cannot_inject_it(self):
        backend = self.native_shape_backend(False, {0x1B})
        backend.assert_target()  # Existing menu owner retains previous behavior.
        raw, fake, _ = self.fixture()
        raw.key_pulse('escape')
        self.assertEqual(fake.events, [('key_down', 'escape'), ('key_up', 'escape')])
        fake.stop_on_escape = True
        before = list(fake.events)
        with self.assertRaisesRegex(ValueError, 'reserved for emergency'):
            raw.key_pulse('escape')
        self.assertEqual(fake.events, before)

    def test_key_callback_runs_before_down_and_explicit_veto_sends_no_key(self):
        raw, backend, _ = self.fixture()
        checked = []
        def veto():
            checked.append(True)
            self.assertTrue(raw.lock.locked())
            self.assertEqual(backend.events, [])
            self.assertEqual(raw.held, [])
            raise InputPreconditionRejected('repair observation expired')
        with self.assertRaisesRegex(InputPreconditionRejected, 'repair observation'):
            raw.key_pulse('t', .06, before_press=veto)
        self.assertEqual(checked, [True])
        self.assertEqual(backend.events, [])
        self.assertFalse(raw.cancel.is_set())
        self.assertEqual(raw.held, [])
        raw.key_pulse('s', .06)  # A separately requested action remains possible.
        self.assertEqual(backend.events, [('key_down', 's'), ('key_up', 's')])

    def test_key_callback_acceptance_preserves_positional_duration_contract(self):
        raw, backend, clock = self.fixture()
        checked = []
        raw.key_pulse('r', .08, before_press=lambda: checked.append(clock.now))
        self.assertEqual(checked, [0.])
        self.assertEqual(backend.events, [('key_down', 'r'), ('key_up', 'r')])
        self.assertGreaterEqual(clock.now, .08)
        self.assertEqual(raw.held, [])

    def test_invalid_key_callback_is_rejected_before_any_io(self):
        raw, backend, _ = self.fixture()
        with self.assertRaisesRegex(ValueError, 'key check must be callable'):
            raw.key_pulse('r', before_press='not a callback')
        self.assertEqual(backend.events, [])
        self.assertFalse(raw.cancel.is_set())

    def test_key_callback_stop_focus_loss_or_plain_failure_stays_hard(self):
        for failure in ('stop', 'focus', 'plain_value_error'):
            with self.subTest(failure=failure):
                raw, backend, _ = self.fixture()
                def callback():
                    if failure == 'stop': raw.stop()
                    elif failure == 'focus': backend.focused = False
                    else: raise ValueError('not an expected precondition veto')
                with self.assertRaises((ValueError, RuntimeError)):
                    raw.key_pulse('r', before_press=callback)
                self.assertEqual(backend.events, [])
                self.assertTrue(raw.cancel.is_set())
                self.assertEqual(raw.held, [])

    def test_key_backend_typed_exception_is_transport_failure_and_releases(self):
        raw, backend, _ = self.fixture()
        original = backend.send
        def send(event, *args):
            original(event, *args)
            if event == 'key_down':
                raise InputPreconditionRejected('mislabelled native transport failure')
        backend.send = send
        with self.assertRaises(InputPreconditionRejected):
            raw.key_pulse('t', before_press=lambda: None)
        self.assertEqual(backend.events, [('key_down', 't'), ('key_up', 't')])
        self.assertTrue(raw.cancel.is_set())
        self.assertEqual(raw.held, [])


if __name__ == '__main__':
    unittest.main()
