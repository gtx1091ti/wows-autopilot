import unittest
from types import SimpleNamespace as NS
from tests import test_ammunition_feedback as ammo_fixtures,test_main_weapon_executor as main_fixtures,test_combat_loop
from wows_autopilot.combat_loop import CombatLoop
from wows_autopilot.main_weapon_executor import MainWeaponExecutor
from wows_autopilot.recording_execution import RecordingExecutionAdapter,RecordingIO


class AmmunitionExecutionBindingTests(unittest.TestCase):
    def fixture(self):
        f=ammo_fixtures.AmmunitionFeedbackTests();f.setUp()
        actor=MainWeaponExecutor(NS(),max_shots=2,clock=lambda:0.)
        actor.context=(f.world.source_session,f.world.battle_serial,f.target)
        c=CombatLoop.__new__(CombatLoop);c.main_executor=actor;c.ammunition_feedback=f.feedback
        c.executed_frame=None;c.execution_failed=False;c.last_execution_outcome=None
        return f,c,actor

    def test_recorded_ammo_keys_block_fire_until_observed_new_reload_cycle(self):
        f,c,actor=self.fixture();initial=c.observe_ammunition(f.world,f.frame,f.clock)
        self.assertFalse(initial['main_release_blocked_by_ammunition'])
        adapter=RecordingExecutionAdapter(c);receipt=adapter.submit_ammunition(f.propose(),f.world,f.frame,f.clock)
        self.assertEqual([a['key'] for a in adapter.actions],['1','1']);self.assertEqual(receipt['native_inputs'],0)
        self.assertEqual(f.feedback.status()['observed_ammo'],'AP');self.assertIsNotNone(f.feedback.pending)
        with self.assertRaisesRegex(ValueError,'blocked'):actor.commit(RecordingIO(),lambda _:None)
        f.advance(ammo='HE',state=4)
        self.assertTrue(c.observe_ammunition(f.world,f.frame,f.clock)['main_release_blocked_by_ammunition'])
        f.advance(state=1)
        accepted=c.observe_ammunition(f.world,f.frame,f.clock)
        self.assertFalse(accepted['main_release_blocked_by_ammunition']);self.assertFalse(actor.release_blockers)
        self.assertFalse(accepted['weapon_release_authorized'])
        self.assertIsNone(actor.candidate)

    def test_selected_ammo_ack_alone_does_not_reopen_fire(self):
        f,c,actor=self.fixture();adapter=RecordingExecutionAdapter(c)
        adapter.submit_ammunition(f.propose(),f.world,f.frame,f.clock)
        f.advance(ammo='HE',state=1)
        state=c.observe_ammunition(f.world,f.frame,f.clock)
        self.assertTrue(state['main_release_blocked_by_ammunition'])
        self.assertIsNone(state['pending']);self.assertTrue(state['reload_validation_required'])

    def test_partial_ammo_recording_is_not_retried_or_called_acknowledged(self):
        f,c,actor=self.fixture();adapter=RecordingExecutionAdapter(c);times=iter([f.clock,f.clock+.8])
        with self.assertRaisesRegex(ValueError,'stale'):
            adapter.submit_ammunition(f.propose(),f.world,f.frame,f.clock,clock_game=lambda:next(times))
        self.assertEqual(len(adapter.actions),1);self.assertTrue(c.execution_failed)
        self.assertTrue(c.last_execution_outcome['partial']);self.assertFalse(c.last_execution_outcome['selection_acknowledged'])
        self.assertIsNotNone(f.feedback.pending);self.assertTrue(actor.release_blockers)

    def test_observation_from_another_battle_cannot_clear_actor_release_gate(self):
        f,c,actor=self.fixture();actor.context=('unrelated',99,f.target)
        state=c.observe_ammunition(f.world,f.frame,f.clock)
        self.assertTrue(state['main_release_blocked_by_ammunition']);self.assertTrue(state['execution_context_mismatch'])

    def test_generic_native_dispatch_never_turns_ammo_request_into_one_unchecked_key(self):
        f=test_combat_loop.CombatLoopTests();f.setUp();d=f.c.prepare(f.f,0,f.now)
        d['auxiliary']={'kind':'ammunition','key':'1','presses':2};d['navigation']['risks']={'terrain_or_ship':0,'torpedo':0,'broadside':0}
        io=RecordingIO()
        with self.assertRaisesRegex(ValueError,'unsupported semantic'):f.c.execute(d,io,0)
        self.assertEqual(io.actions,[])

    def test_release_blocker_cancels_existing_final_candidate(self):
        f=main_fixtures.MainWeaponExecutorTests();f.setUp();f.candidate();reservations=[]
        f.actor.set_release_blocker('ammunition','reload_validation_required')
        with self.assertRaisesRegex(ValueError,'blocked'):f.actor.commit(f.io,reservations.append)
        self.assertEqual(reservations,[]);self.assertIsNone(f.actor.candidate);self.assertIsNone(f.actor.pending)
        f.actor.set_release_blocker('ammunition',None)
        with self.assertRaisesRegex(ValueError,'no current'):f.actor.commit(f.io,reservations.append)

    def test_ammo_guard_can_cancel_second_salvo_press_and_preserve_first_receipt(self):
        f=main_fixtures.MainWeaponExecutorTests();f.setUp();f.candidate();original=f.backend.send;reservations=[]
        def send(event,*args):
            original(event,*args)
            if event=='mouse_down':f.actor.set_release_blocker('ammunition','selection_changed_during_input')
        f.backend.send=send
        shot=f.actor.commit(f.io,reservations.append,fire_mode='salvo')
        self.assertEqual(len(reservations),1);self.assertEqual(f.actor.shots[0]['input_progress']['mouse_downs_confirmed'],1)
        self.assertTrue(f.actor.shots[0]['input_partial']);self.assertIs(f.actor.active_shot,f.actor.shots[0])
        self.assertIn('blocked',shot['input_deferral_reason'])
        self.assertFalse(f.actor.stopped);self.assertFalse(f.io.cancel.is_set())


if __name__=='__main__':unittest.main()
