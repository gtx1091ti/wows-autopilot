"""Mock backends only: importing Win32 input does not construct User32."""
import unittest
from types import SimpleNamespace as NS

from wows_autopilot.windows_input import BoundedInput
import tests.test_windows_input as input_fixtures
import tests.test_main_weapon_executor as main_fixtures


class AtomicSalvoInputTests(unittest.TestCase):
    def make(self, callback=None, backend=None):
        clock=input_fixtures.Clock(callback)
        backend=backend or input_fixtures.FakeBackend()
        return BoundedInput(backend,lambda:clock.now,clock.sleep),backend,clock

    def test_two_pairs_have_one_owner_and_recheck_before_each_down(self):
        io,backend,clock=self.make();checks=[];progress={}
        def before():
            self.assertTrue(io.lock.locked())
            with self.assertRaisesRegex(RuntimeError,'another input action'):
                io.key_pulse('w')
            checks.append(clock.now)
        result=io.double_click(before_press=before,progress=progress)
        self.assertIs(result,progress)
        self.assertEqual(backend.events,[('mouse_down','left'),('mouse_up','left')]*2)
        self.assertEqual(len(checks),2)
        self.assertAlmostEqual(checks[1]-checks[0],.08)
        self.assertEqual(progress['mouse_down_attempts'],2)
        self.assertEqual(progress['mouse_downs_confirmed'],2)
        self.assertEqual(progress['mouse_ups_confirmed'],2)
        self.assertEqual(progress['completed_clicks'],2)
        self.assertTrue(progress['sequence_complete'])
        self.assertEqual(io.held,[]);self.assertFalse(io.lock.locked())

    def test_second_deadline_rejects_before_second_mouse_down(self):
        io,backend,clock=self.make();progress={}
        def before():
            if clock.now>.06:raise ValueError('deadline elapsed')
        with self.assertRaisesRegex(ValueError,'deadline'):
            io.double_click(before_press=before,progress=progress)
        self.assertEqual(backend.events,[('mouse_down','left'),('mouse_up','left')])
        self.assertEqual(progress['mouse_downs_confirmed'],1)
        self.assertEqual(progress['completed_clicks'],1)
        self.assertFalse(progress['sequence_complete']);self.assertTrue(io.cancel.is_set())
        self.assertEqual(io.held,[])

    def test_focus_loss_between_clicks_cannot_insert_second(self):
        io,backend,clock=self.make();progress={}
        clock.callback=lambda:setattr(backend,'focused',clock.now<.05)
        with self.assertRaisesRegex(RuntimeError,'focus lost'):
            io.double_click(progress=progress)
        self.assertEqual(backend.events,[('mouse_down','left'),('mouse_up','left')])
        self.assertEqual(progress['completed_clicks'],1);self.assertEqual(io.held,[])

    def test_transport_down_failure_is_unverified_and_still_released(self):
        io,backend,_=self.make();backend.fail_event='mouse_down';progress={}
        with self.assertRaisesRegex(RuntimeError,'transport'):
            io.double_click(progress=progress)
        self.assertEqual(progress['mouse_down_attempts'],1)
        self.assertEqual(progress['mouse_downs_confirmed'],0)
        self.assertTrue(progress['transport_outcome_unverified'])
        self.assertEqual(backend.events[-1],('mouse_up','left'));self.assertEqual(io.held,[])

    def test_release_failure_retries_cleanup_and_cannot_send_second(self):
        io,backend,_=self.make();backend.fail_event='mouse_up';progress={}
        with self.assertRaisesRegex(RuntimeError,'release failed'):
            io.double_click(progress=progress)
        self.assertEqual(sum(e[0]=='mouse_down' for e in backend.events),1)
        self.assertEqual(sum(e[0]=='mouse_up' for e in backend.events),2)
        self.assertTrue(progress['release_outcome_unverified'])
        self.assertEqual(io.held,[]);self.assertTrue(io.cancel.is_set())

    def test_modifier_and_cursor_are_owned_for_whole_double_click(self):
        io,backend,_=self.make();progress={}
        io.double_click((20,30),ctrl=True,progress=progress)
        self.assertEqual(backend.events,[('key_down','ctrl'),('move_absolute',20,30),
            ('mouse_down','left'),('mouse_up','left'),('mouse_down','left'),('mouse_up','left'),('key_up','ctrl')])
        self.assertEqual(progress['completed_clicks'],2)

    def test_invalid_sequence_parameters_never_reach_backend(self):
        io,backend,_=self.make()
        for kwargs in ({'duration':.5},{'interval':.5},{'interval':0},{'progress':[]},{'before_press':3}):
            with self.assertRaises(ValueError):io.double_click(**kwargs)
        self.assertEqual(backend.events,[])


class MainSalvoBindingTests(unittest.TestCase):
    def fixture(self):
        fixture=main_fixtures.MainWeaponExecutorTests(methodName='runTest')
        fixture.setUp();fixture.candidate();return fixture

    def test_explicit_salvo_uses_one_reservation_two_clicks_and_one_allowance(self):
        f=self.fixture();f.actor.max_shots=1;reserved=[]
        shot=f.actor.commit(f.io,lambda s:reserved.append(s['number']),fire_mode='salvo')
        self.assertEqual(reserved,[1]);self.assertEqual(len(f.actor.shots),1)
        self.assertEqual(shot['fire_mode'],'salvo');self.assertEqual(shot['requested_clicks'],2)
        self.assertEqual(shot['input_progress']['completed_clicks'],2)
        self.assertTrue(shot['input_inserted']);self.assertTrue(shot['input_sequence_complete'])
        self.assertFalse(shot['input_partial']);self.assertFalse(shot['gun_count_verified_from_input'])
        self.assertAlmostEqual(shot['input_game_clock'],100.4)
        self.assertAlmostEqual(shot['last_input_game_clock'],100.48)
        with self.assertRaises(ValueError):f.actor.commit(f.io,lambda _:self.fail('second reservation'),fire_mode='salvo')

    def test_default_single_remains_one_click(self):
        f=self.fixture();shot=f.actor.commit(f.io,lambda _:None)
        self.assertEqual(shot['fire_mode'],'single');self.assertEqual(shot['requested_clicks'],1)
        self.assertEqual(sum(e[0]=='mouse_down' for e in f.backend.events),1)

    def test_fast_tracking_keeps_both_presses_current_after_a_slow_reservation(self):
        f=self.fixture()
        f.actor.timed_salvos=True
        f.actor.candidate['fast_tracking']=True
        shot=f.actor.commit(f.io,lambda s:f.clock.sleep(.065),fire_mode='salvo')
        self.assertEqual(shot['input_progress']['completed_clicks'],2)
        self.assertAlmostEqual(shot['last_input_game_clock']-shot['input_game_clock'],.044)
        self.assertLessEqual(shot['input_freshness']['ages_seconds']['geometry'],.15)
        self.assertNotIn('timed_salvo',shot)

    def test_short_pair_preserves_the_full_margin_at_the_actual_spacing(self):
        # Withdrawal 7 #4. The first pre-press observation was 88.275 ms
        # old. The 26 ms pair plus the original 35 ms guard still fits.
        for age,allowed in ((.088275,True),(.090,False)):
            f=self.fixture()
            f.actor.timed_salvos=f.actor.poll_reload_edge=True
            f.actor.candidate['fast_tracking']=True
            shot=f.actor.commit(f.io,lambda s:f.clock.sleep(age),fire_mode='salvo')
            self.assertEqual(shot['input_sequence_complete'],allowed)
            self.assertEqual(shot['input_progress']['completed_clicks'],2 if allowed else 0)
            if allowed:
                self.assertAlmostEqual(shot['last_input_game_clock']-shot['input_game_clock'],.026)
            else:
                self.assertIn('headroom',shot['input_deferral_reason'])
            self.assertFalse(f.io.held)

    def test_lost_reservation_headroom_does_not_leave_a_partial_click(self):
        f=self.fixture()
        f.actor.timed_salvos=True
        f.actor.candidate['fast_tracking']=True
        shot=f.actor.commit(f.io,lambda s:f.clock.sleep(.081),fire_mode='salvo')
        self.assertFalse(shot['input_inserted'])
        self.assertEqual(shot['input_progress']['completed_clicks'],0)
        self.assertIn('headroom',shot['input_deferral_reason'])
        self.assertTrue(shot['reservation_consumed'])
        self.assertFalse(shot['retry_same_sequence_allowed'])
        self.assertFalse(f.backend.events)

    def test_unpredicted_second_deadline_keeps_partial_and_allows_navigation(self):
        f=self.fixture();candidate=f.actor.candidate;reserved=[]
        def shorten():
            if f.clock.now>=.45:candidate['release_deadline_game_clock']=100.46
        f.clock.callback=shorten
        shot=f.actor.commit(f.io,lambda s:reserved.append(s['number']),fire_mode='salvo')
        self.assertEqual(reserved,[1]);self.assertTrue(shot['input_inserted'])
        self.assertFalse(shot['input_sequence_complete']);self.assertTrue(shot['input_partial'])
        self.assertEqual(shot['input_progress']['mouse_downs_confirmed'],1)
        self.assertEqual(shot['input_progress']['completed_clicks'],1)
        self.assertFalse(f.actor.stopped);self.assertFalse(f.io.cancel.is_set());self.assertIs(f.actor.active_shot,shot)
        self.assertEqual(sum(e[0]=='mouse_down' for e in f.backend.events),1)
        self.assertTrue(any(e['kind']=='shot_input_deferred' for e in f.actor.events))
        self.assertIn('global main order expired',shot['input_deferral_reason'])
        self.assertFalse(shot['retry_same_sequence_allowed']);self.assertTrue(shot['reservation_consumed'])
        self.assertEqual(f.io.held,[])
        f.io.key_pulse('s')
        self.assertEqual(f.backend.events[-2:],[('key_down','s'),('key_up','s')])
        with self.assertRaises(ValueError):f.actor.commit(f.io,lambda _:self.fail('partial retried'),fire_mode='salvo')

    def test_local_freshness_can_expire_only_for_second_click(self):
        f=self.fixture()
        shot=f.actor.commit(f.io,lambda _:f.clock.sleep(.08),fire_mode='salvo')
        self.assertEqual(shot['input_progress']['completed_clicks'],1)
        self.assertTrue(shot['input_partial']);self.assertFalse(f.actor.stopped)
        self.assertIn('observation expired',shot['input_deferral_reason'])
        self.assertFalse(f.io.cancel.is_set())

    def test_foreseeable_global_lease_expiry_defers_before_reservation(self):
        f=self.fixture();f.actor.lease_expires_monotonic=.46
        pending=f.actor.pending
        self.assertIsNone(f.actor.commit(f.io,lambda _:self.fail('short lease reserved'),fire_mode='salvo'))
        self.assertEqual(f.actor.shots,[]);self.assertEqual(f.backend.events,[])
        self.assertIs(f.actor.pending,pending);self.assertIsNone(f.actor.candidate)
        self.assertFalse(f.actor.stopped)

    def test_foreseeable_weapon_expiry_waits_for_fresh_frame_without_losing_final_lead(self):
        f=self.fixture();pending=f.actor.pending;f.clock.sleep(.04)
        self.assertIsNone(f.actor.commit(f.io,lambda _:self.fail('stale salvo reserved'),fire_mode='salvo'))
        self.assertEqual(f.actor.shots,[]);self.assertEqual(f.backend.events,[])
        self.assertIs(f.actor.pending,pending);self.assertFalse(f.actor.stopped)
        self.assertIn('insufficient_weapon_headroom',f.actor.waiting_reason)
        # A genuinely new weapon/geometry frame updates the candidate, while
        # the existing frozen lead stays intact and no threshold is extended.
        f.observe(3);reserved=[]
        shot=f.actor.commit(f.io,lambda s:reserved.append(s['number']),fire_mode='salvo')
        self.assertEqual(reserved,[1]);self.assertTrue(shot['input_sequence_complete'])

    def test_foreseeable_game_lease_expiry_defers_zero_inputs(self):
        f=self.fixture();f.actor.candidate['release_deadline_game_clock']=100.46
        self.assertIsNone(f.actor.commit(f.io,lambda _:self.fail('short game lease reserved'),fire_mode='salvo'))
        self.assertEqual(f.actor.shots,[]);self.assertEqual(f.backend.events,[])
        self.assertIn('insufficient_global_game_lease_headroom',f.actor.waiting_reason)

    def test_reservation_event_keeps_its_before_input_snapshot(self):
        f=self.fixture();shot=f.actor.commit(f.io,lambda _:None,fire_mode='salvo')
        reserved=next(e for e in f.actor.events if e['kind']=='shot_reserved')
        inserted=next(e for e in f.actor.events if e['kind']=='shot_input')
        self.assertEqual(reserved['input_progress']['mouse_downs_confirmed'],0)
        self.assertEqual(reserved['input_press_checks'],[])
        self.assertEqual(inserted['input_progress']['mouse_downs_confirmed'],2)
        shot['input_progress']['mouse_downs_confirmed']=99
        self.assertEqual(inserted['input_progress']['mouse_downs_confirmed'],2)

    def test_context_change_between_clicks_revokes_remaining_input(self):
        f=self.fixture();changed=[]
        def change():
            if f.clock.now>=.45 and not changed:
                changed.append(True);f.actor.synchronize(('s',1,8),100+f.clock.now)
        f.clock.callback=change
        shot=f.actor.commit(f.io,lambda _:None,fire_mode='salvo')
        self.assertEqual(shot['target_id'],7);self.assertEqual(shot['input_progress']['completed_clicks'],1)
        self.assertTrue(shot['input_partial']);self.assertFalse(f.actor.stopped)
        self.assertIn('context changed',shot['input_deferral_reason'])

    def test_mutating_frozen_lead_during_reservation_rejects_all_input(self):
        f=self.fixture()
        def change(_):f.actor.pending['lead']['aim_part']='waterline'
        shot=f.actor.commit(f.io,change,fire_mode='salvo')
        self.assertEqual(f.backend.events,[]);self.assertEqual(len(f.actor.shots),1)
        self.assertIn('context changed',shot['input_deferral_reason'])
        self.assertFalse(shot['input_inserted']);self.assertFalse(f.actor.stopped)

    def test_missing_atomic_capability_or_invalid_mode_does_not_reserve(self):
        f=self.fixture();legacy=NS(click=lambda **_:None)
        with self.assertRaisesRegex(ValueError,'atomic double-click'):
            f.actor.commit(legacy,lambda _:self.fail('unavailable capability reserved'),fire_mode='salvo')
        with self.assertRaisesRegex(ValueError,'single or salvo'):
            f.actor.commit(f.io,lambda _:self.fail('invalid mode reserved'),fire_mode='burst')
        self.assertIsNotNone(f.actor.candidate);self.assertEqual(f.actor.shots,[])

    def test_legacy_single_adapter_is_supported_without_inventing_release_confirmation(self):
        f=self.fixture();calls=[]
        def click(*,before_press):before_press();calls.append('click')
        shot=f.actor.commit(NS(click=click),lambda _:None)
        self.assertEqual(calls,['click']);self.assertTrue(shot['input_sequence_complete'])
        self.assertFalse(shot['input_progress']['release_confirmation_available'])

    def test_partial_input_outcome_is_observed_without_replaying_remaining_click(self):
        f=self.fixture();f.actor.commit(f.io,lambda _:f.clock.sleep(.08),fire_mode='salvo')
        count=len(f.backend.events);shot=f.actor.shots[0]
        f.world.sequence=f.frame['sequence']=3;f.world.game_clock=shot['input_game_clock']+8.1
        f.world.ships[0].hp=900
        f.actor.observe_frame(f.world,f.frame,{'ready_ui_gun_ids':[]},f.world.game_clock)
        self.assertEqual(shot['observed_hp_loss'],100)
        self.assertFalse(f.actor.stopped);self.assertEqual(len(f.backend.events),count)
        self.assertIsNone(f.actor.active_shot)

    def test_operator_stop_during_salvo_remains_a_hard_stop(self):
        f=self.fixture()
        f.clock.callback=lambda:f.io.stop() if f.clock.now>=.45 else None
        with self.assertRaisesRegex(RuntimeError,'input stopped'):
            f.actor.commit(f.io,lambda _:None,fire_mode='salvo')
        self.assertTrue(f.actor.stopped);self.assertTrue(f.io.cancel.is_set())
        self.assertTrue(f.actor.shots[0]['input_inserted']);self.assertEqual(f.io.held,[])
        with self.assertRaises(RuntimeError):f.io.key_pulse('s')

    def test_actor_stop_during_salvo_is_not_a_recoverable_precondition(self):
        f=self.fixture();changed=[]
        def stop():
            if f.clock.now>=.45 and not changed:changed.append(True);f.actor.stop()
        f.clock.callback=stop
        with self.assertRaisesRegex(RuntimeError,'executor stopped'):
            f.actor.commit(f.io,lambda _:None,fire_mode='salvo')
        self.assertTrue(f.actor.stopped);self.assertTrue(f.io.cancel.is_set())
        self.assertEqual(f.actor.shots[0]['input_progress']['completed_clicks'],1)

    def test_transport_failure_is_not_softened_into_a_precondition_deferral(self):
        f=self.fixture();f.backend.fail_event='mouse_down'
        with self.assertRaisesRegex(RuntimeError,'transport'):
            f.actor.commit(f.io,lambda _:None,fire_mode='salvo')
        self.assertTrue(f.actor.stopped);self.assertTrue(f.io.cancel.is_set())
        self.assertTrue(f.actor.shots[0]['input_progress']['transport_outcome_unverified'])
        self.assertNotIn('input_deferral_reason',f.actor.shots[0])


if __name__=='__main__':unittest.main()
