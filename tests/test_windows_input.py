import ctypes
import threading
import unittest

from wows_autopilot.windows_input import BoundedInput, MenuInput, INPUT, OperatorTakeover, absolute_coordinates
from wows_autopilot.operator_control import OperatorControl


class FakeBackend:
    def __init__(self):
        self.events = []
        self.focused = True
        self.fail_event = None

    def assert_target(self):
        if not self.focused:
            raise RuntimeError('focus lost')

    def send(self, event, *values):
        self.events.append((event, *values))
        if event == self.fail_event:
            raise RuntimeError('injected transport failure')


class Clock:
    def __init__(self, callback=None):
        self.now = 0
        self.callback = callback

    def sleep(self, duration):
        self.now += duration
        if self.callback:
            self.callback()


class NativeInputTests(unittest.TestCase):
    def controlled(self):
        io,backend,clock=self.make()
        io.operator_control=OperatorControl(123,user=object(),show_badge=False,clock=lambda:clock.now)
        return io,backend,clock

    def test_insert_after_preparation_rejects_key_and_stale_epoch(self):
        io,backend,_=self.controlled()
        switch=io.operator_control
        with self.assertRaises(OperatorTakeover):
            io.key_pulse('e',before_press=lambda:switch.toggle('hotkey'))
        self.assertEqual(backend.events,[])
        self.assertFalse(io.cancel.is_set())
        self.assertEqual(io.held,[])
        switch.toggle('hotkey')
        for action in (lambda:io.aim_step(6,0),lambda:io.click((3,4)),lambda:io.key_pulse('q')):
            with self.assertRaises(OperatorTakeover):action()
        self.assertEqual(backend.events,[])
        io.operator_epoch=switch.ownership()[1]
        io.key_pulse('q')
        self.assertEqual(backend.events,[('key_down','q'),('key_up','q')])

    def test_insert_interrupts_click_dwell_and_only_releases_owned_modifier(self):
        io,backend,clock=self.controlled()
        clock.callback=lambda:io.operator_control.toggle('hotkey')
        with self.assertRaises(OperatorTakeover):
            io.click((10,20),ctrl=True)
        self.assertEqual(backend.events,[('key_down','ctrl'),('key_up','ctrl')])
        self.assertFalse(io.cancel.is_set())

    def test_insert_on_second_down_never_reports_unattempted_click(self):
        io,backend,_=self.controlled()
        progress={}
        def before():
            if progress['completed_clicks']==1:io.operator_control.toggle('hotkey')
        with self.assertRaises(OperatorTakeover):
            io.double_click(before_press=before,progress=progress)
        self.assertEqual(backend.events,[('mouse_down','left'),('mouse_up','left')])
        self.assertEqual(progress['mouse_down_attempts'],1)
        self.assertFalse(progress['transport_outcome_unverified'])
        self.assertFalse(progress['release_outcome_unverified'])

    def test_takeover_serializes_with_send_but_not_the_dwell(self):
        io,backend,_=self.controlled()
        entered=threading.Event()
        requested=threading.Event()
        sent=threading.Event()
        def send(event,*args):
            if event=='move_relative':
                entered.set()
                self.assertTrue(requested.wait(1))
                self.assertFalse(io.operator_control.history)
                sent.set()
        backend.send=send
        def handoff():
            if entered.wait(1):
                requested.set()
                io.operator_control.toggle('hotkey')
        thread=threading.Thread(target=handoff)
        thread.start()
        io.aim_step(1,0)
        thread.join(1)
        self.assertFalse(thread.is_alive())
        self.assertTrue(sent.is_set())
        self.assertTrue(io.operator_control.manual)
        with self.assertRaises(OperatorTakeover):io.aim_step(1,0)

    def test_known_lower_integrity_stops_before_input(self):
        backend=FakeBackend()
        backend.input_levels=(8192,12288)
        for cls in (BoundedInput,MenuInput):
            with self.assertRaisesRegex(RuntimeError,'integrity below game'):
                cls(backend)
        self.assertFalse(backend.events)
        for levels in ((8192,8192),(12288,8192),(None,8192)):
            backend.input_levels=levels
            BoundedInput(backend).check()
        self.assertFalse(backend.events)

    def test_only_menu_waits_for_verified_position_and_separate_hover(self):
        clock=Clock()
        backend=FakeBackend()
        observed=[]
        def matches(point):
            self.assertEqual(point,(1578,1000))
            observed.append(clock.now)
            return clock.now>=.04
        backend.menu_cursor_matches=matches
        io=MenuInput(backend,clock=lambda:clock.now,sleep=clock.sleep)
        io.click((1578,1000),before_press=lambda:backend.events.append(('rechecked',)))
        self.assertEqual(backend.events,[('move_absolute',1578,1000),('rechecked',),('mouse_down','left'),('mouse_up','left')])
        self.assertGreaterEqual(observed[-1]-observed[-2],.119)
        self.assertGreaterEqual(clock.now-observed[-1],.079)

    def test_menu_never_presses_or_repositions_on_lost_cursor(self):
        for arrives in (False,True):
            clock=Clock()
            backend=FakeBackend()
            backend.menu_cursor_matches=lambda p:arrives and clock.now<.1
            io=MenuInput(backend,clock=lambda:clock.now,sleep=clock.sleep)
            with self.assertRaisesRegex(RuntimeError,'no press issued'):io.click((1578,1000))
            self.assertLess(clock.now,.27)
            self.assertEqual(backend.events,[('move_absolute',1578,1000)])
            self.assertFalse(io.held)

    def test_menu_checks_focus_while_waiting(self):
        backend=FakeBackend()
        clock=Clock(lambda:setattr(backend,'focused',False))
        backend.menu_cursor_matches=lambda p:True
        io=MenuInput(backend,clock=lambda:clock.now,sleep=clock.sleep)
        with self.assertRaisesRegex(RuntimeError,'focus lost'):io.click((200,250))
        self.assertEqual(backend.events,[('move_absolute',200,250)])

    def test_priority_click_separates_hover_down_and_modifier_release(self):
        clock=Clock();backend=FakeBackend();times={}
        send=backend.send
        def timed(event,*args):
            times[event]=clock.now
            send(event,*args)
        backend.send=timed
        io,_,_=self.make(backend,clock)
        io.click((4,5),ctrl=True)
        self.assertGreaterEqual(times['mouse_down']-times['move_absolute'],.034)
        self.assertAlmostEqual(times['move_absolute']-times['key_down'],.040)
        self.assertAlmostEqual(times['mouse_down']-times['move_absolute'],.035)
        self.assertGreaterEqual(times['key_up']-times['mouse_up'],.024)
        self.assertLess(times['mouse_down'],.15)
        self.assertEqual(io.held,[])

    def test_temporary_foreground_loss_releases_key_and_resumes_after_return(self):
        from wows_autopilot.windows_input import InputFocusUnavailable
        backend=FakeBackend()
        def check():
            if not backend.focused:raise InputFocusUnavailable('waiting for foreground')
        backend.assert_target=check
        clock=Clock(lambda:setattr(backend,'focused',False))
        io,_,_=self.make(backend,clock)
        with self.assertRaises(InputFocusUnavailable):io.key_pulse('w')
        self.assertFalse(io.cancel.is_set())
        self.assertEqual(backend.events,[('key_down','w'),('key_up','w')])
        backend.focused=True;clock.callback=None
        io.key_pulse('w')
        self.assertEqual(len(backend.events),4)

    def make(self, backend=None, clock=None):
        backend, clock = backend or FakeBackend(), clock or Clock()
        return BoundedInput(backend, lambda: clock.now, clock.sleep), backend, clock

    def test_native_structure_has_windows_x64_layout(self):
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            self.assertEqual(ctypes.sizeof(INPUT), 40)

    def test_ctrl_click_sequence_releases_mouse_before_control(self):
        io, backend, clock = self.make()
        io.click((600, 300), ctrl=True)
        self.assertEqual(backend.events, [('key_down', 'ctrl'), ('move_absolute', 600, 300),
            ('mouse_down', 'left'), ('mouse_up', 'left'), ('key_up', 'ctrl')])
        self.assertEqual(io.held, [])

    def test_focus_loss_during_hold_releases_and_latches_stop(self):
        backend = FakeBackend()
        clock = Clock(lambda: setattr(backend, 'focused', False))
        io, _, _ = self.make(backend, clock)
        with self.assertRaises(RuntimeError):
            io.key_pulse('a', .2)
        self.assertEqual(backend.events, [('key_down', 'a'), ('key_up', 'a')])
        self.assertTrue(io.cancel.is_set())

    def test_ctrl_click_transport_failure_still_releases_both_inputs(self):
        io, backend, _ = self.make()
        backend.fail_event = 'mouse_down'
        with self.assertRaises(RuntimeError):
            io.click((600, 300), ctrl=True)
        self.assertEqual(backend.events[-2:], [('mouse_up', 'left'), ('key_up', 'ctrl')])

    def test_failed_keydown_also_gets_release_attempt(self):
        io, backend, _ = self.make()
        backend.fail_event = 'key_down'
        with self.assertRaises(RuntimeError):
            io.key_pulse('w')
        self.assertEqual(backend.events[-1], ('key_up', 'w'))

    def test_reentrant_actions_rejected(self):
        io, backend, _ = self.make()
        io.lock.acquire()
        try:
            with self.assertRaises(RuntimeError):
                io.click()
            self.assertEqual(backend.events, [])
        finally:
            io.lock.release()

    def test_pulse_duration_and_key_allowlist(self):
        io, backend, _ = self.make()
        for key, duration in [('a', 10), ('a', -1), ('enter', .06), ('win', .06)]:
            with self.assertRaises(ValueError):
                io.key_pulse(key, duration)
        self.assertEqual(backend.events, [])

    def test_emergency_stop_during_click_releases_modifier(self):
        io, backend, clock = self.make()
        clock.callback = io.stop
        with self.assertRaises(RuntimeError):
            io.click((600, 300), ctrl=True)
        self.assertEqual(backend.events, [('key_down', 'ctrl'), ('key_up', 'ctrl')])

    def test_multiple_monitor_coordinates(self):
        self.assertEqual(absolute_coordinates(-1920, 0, (-1920, 0, 4480, 1440)), (0, 0))
        self.assertEqual(absolute_coordinates(2559, 1439, (-1920, 0, 4480, 1440)), (65535, 65535))
        with self.assertRaises(ValueError):
            absolute_coordinates(2560, 0, (-1920, 0, 4480, 1440))

    def test_relative_aim_is_bounded(self):
        io, backend, _ = self.make()
        io.aim_step(12, -3)
        self.assertEqual(backend.events, [('move_relative', 12, -3)])
        with self.assertRaises(ValueError):
            io.aim_step(81, 0)


if __name__ == '__main__':
    unittest.main()

class IndependentPulseTests(unittest.TestCase):
    def test_handoff_between_parallel_axes_blocks_second_press_and_releases_first(self):
        self.make_io()
        self.io.operator_control=OperatorControl(1,user=object(),show_badge=False)
        def preflight(k):
            if k=='e':self.io.operator_control.toggle('hotkey')
        with self.assertRaises(OperatorTakeover):
            self.io.helm_pulses(['w','e'],preflight,lambda key:None)
        self.assertEqual(self.backend.events,[('key_down','w'),('key_up','w')])
        self.assertFalse(self.io.cancel.is_set())
        self.assertFalse(self.io.held)

    def make_io(self):
        self.backend = FakeBackend()
        self.clock = Clock()
        self.io = BoundedInput(self.backend, lambda: self.clock.now, self.clock.sleep, independent_pulses=True)
        self.addCleanup(self.io.release_all)

    def advance(self, seconds):
        with self.io._pulse_condition:
            self.clock.now += seconds
            self.io._pulse_condition.notify_all()

    def test_overlapping_helm_support_and_camera(self):
        self.make_io()
        keys = []
        self.io.helm_pulses(['w','q'], lambda k: None, keys.append, duration=.12)
        for key in 'rty':
            self.io.key_pulse(key, .06)
        self.io.aim_step(7, -1)
        self.assertEqual(keys, ['w','q'])
        self.assertEqual(self.clock.now, 0)
        self.assertEqual(self.backend.events, [('key_down', k) for k in 'wqrty'] + [('move_relative',7,-1)])
        thread = self.io._release_thread
        self.advance(.07)
        self.io.key_pulse('r', .06)
        self.assertEqual([e[1] for e in self.backend.events if e[0]=='key_up'],list('rty'))
        self.advance(.07)
        thread.join(1)
        self.assertFalse(thread.is_alive())
        self.assertEqual(sorted(e[1] for e in self.backend.events if e[0]=='key_up'),sorted('wqrtyr'))

    def test_conflict_does_not_cancel_other_axes_or_reserve_early(self):
        from wows_autopilot.windows_input import InputPreconditionRejected
        self.make_io()
        before=[]
        self.io.key_pulse('w')
        for key in ('w','s'):
            with self.assertRaises(InputPreconditionRejected):
                self.io.key_pulse(key, before_press=lambda:before.append(key))
        self.io.key_pulse('q')
        self.assertEqual(before,[])
        self.assertFalse(self.io.cancel.is_set())
        self.io.stop()
        self.assertEqual(self.backend.events,[('key_down','w'),('key_down','q'),('key_up','w'),('key_up','q')])
        self.io.release_all()
        self.assertEqual(len(self.backend.events),4)

    def test_focus_loss_releases_without_another_application_tick(self):
        from wows_autopilot.windows_input import InputFocusUnavailable
        self.make_io()
        def check():
            if not self.backend.focused:
                raise InputFocusUnavailable('test')
        self.backend.assert_target=check
        self.io.key_pulse('t')
        thread=self.io._release_thread
        self.backend.focused=False
        thread.join(1)
        self.assertEqual(self.backend.events,[('key_down','t'),('key_up','t')])
        self.assertFalse(self.io.cancel.is_set())

    def test_failure_of_second_down_releases_both_keys(self):
        self.make_io()
        self.io.key_pulse('w')
        self.backend.fail_event='key_down'
        with self.assertRaises(RuntimeError):
            self.io.key_pulse('e')
        self.assertTrue(self.io.cancel.is_set())
        self.assertCountEqual([e[1] for e in self.backend.events if e[0]=='key_up'],['w','e'])

    def test_failed_release_does_not_drop_a_key_or_repeat_a_down(self):
        backend = FakeBackend()
        io = BoundedInput(backend, clock=lambda:0., independent_pulses=True)
        original = backend.send
        def fail_first_up(event,key):
            original(event,key)
            if event=='key_up' and key=='w':
                backend.send=original
                raise RuntimeError('transport')
        backend.send=fail_first_up
        io.helm_pulses(['w','e'],lambda k:None,lambda k:None)
        with self.assertRaisesRegex(RuntimeError,'independent key release'):
            io.stop()
        self.assertEqual(backend.events,[('key_down','w'),('key_down','e'),
                                        ('key_up','w'),('key_up','e'),('key_up','w')])
        with self.assertRaises(RuntimeError):
            io.key_pulse('s')
        self.assertEqual(len(backend.events),5)

    def test_stop_does_not_depend_on_reading_clock(self):
        backend = FakeBackend()
        io = BoundedInput(backend,clock=lambda:0.,independent_pulses=True)
        def broken_clock():
            raise RuntimeError('clock failed')
        with io._pulse_condition:
            io.key_pulse('q')
            io.clock=broken_clock
            io.stop()
        self.assertEqual(backend.events,[('key_down','q'),('key_up','q')])
