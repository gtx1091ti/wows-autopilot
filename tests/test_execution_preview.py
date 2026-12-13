import copy,unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock,patch
from tests import test_combat_loop,test_foundation_combat_integration
from wows_autopilot.control_rollout import Controls
from wows_autopilot.execution_arbitration import choose_input
from wows_autopilot.recording_execution import RecordingExecutionAdapter,RecordingIO


class ExecutionPreviewTests(unittest.TestCase):
    def setup_loop(self,foundation=False):
        if foundation:
            base,controller=test_foundation_combat_integration.FoundationCombatIntegrationTests().fixture()
        else:
            base=test_combat_loop.CombatLoopTests();base.setUp();controller=base.c
        decision=controller.prepare(base.f,0,base.now,planning_only=foundation)
        decision['auxiliary']=None;decision['view_action']=None
        decision['navigation']['control']={'telegraph':2,'rudder':-1}
        decision['navigation']['risks']={'terrain_or_ship':0,'torpedo':0,'broadside':0}
        return base,controller,decision

    def acknowledged_next(self,decision,sequence_delta,at,controls):
        d=dict(decision);d['world']=replace(decision['world'],sequence=decision['world'].sequence+sequence_delta,
            game_clock=decision['world'].game_clock+at,telegraph=controls.telegraph,rudder_command=controls.rudder,age_seconds=0)
        d['prepared_at']=at;d['current']=controls
        return d

    def test_preview_does_not_reserve_unsent_controls_or_consume_frame(self):
        _,c,d=self.setup_loop()
        a=c.preview_execution(d,0);b=c.preview_execution(d,0)
        self.assertEqual(a['action'],b['action']);self.assertEqual(a['action']['key'],'w')
        self.assertIsNone(c.feedback.pending);self.assertIsNone(c.executed_frame);self.assertFalse(a['execute'])

    def test_foundation_recording_adapter_uses_same_dispatcher_without_native_backend(self):
        _,c,d=self.setup_loop(foundation=True)
        with patch('wows_autopilot.windows_input.Win32Backend',side_effect=AssertionError('native backend forbidden')):
            adapter=RecordingExecutionAdapter(c);action=adapter.submit(d,0)
        self.assertEqual(action['key'],'w');self.assertEqual(adapter.actions[0]['key'],'w')
        self.assertEqual(c.feedback.pending[0],Controls(1,0));self.assertTrue(adapter.previews[0]['offline_only'])
        with self.assertRaisesRegex(ValueError,'offline'):c.execute(d,RecordingIO(),0)
        view=adapter.actions;view.clear();self.assertEqual(len(adapter.actions),1)
        with self.assertRaises(TypeError):RecordingExecutionAdapter(c,RecordingIO())

    def test_navigation_rate_limit_survives_new_frame_and_ack(self):
        _,c,d=self.setup_loop();io=RecordingIO();c.execute(d,io,0)
        early=self.acknowledged_next(d,1,.2,Controls(1,0))
        self.assertIsNone(c.execute(early,io,.2));self.assertEqual(len(io.actions),1)
        later=self.acknowledged_next(d,2,.5,Controls(1,0))
        self.assertEqual(c.execute(later,io,.5)['key'],'w');self.assertEqual(len(io.actions),2)

    def test_waiting_for_observed_control_ack_does_not_send_another_key(self):
        _,c,d=self.setup_loop();adapter=RecordingExecutionAdapter(c);adapter.submit(d,0)
        unconfirmed=self.acknowledged_next(d,1,1,Controls(0,0))
        self.assertIsNone(adapter.submit(unconfirmed,1));self.assertEqual(len(adapter.actions),1)
        with self.assertRaisesRegex(RuntimeError,'acknowledged'):
            adapter.submit(self.acknowledged_next(d,2,3.1,Controls(0,0)),3.1)

    def test_stale_screen_lock_and_camera_step_are_not_reused(self):
        _,c,d=self.setup_loop();d['auxiliary']={'kind':'secondary_lock','point':[10,20],'target_id':1}
        d['view_action']={'kind':'camera_track','delta':[5,5]}
        p=c.preview_execution(d,.2,allow_navigation=False)
        self.assertIsNone(p['action']);self.assertAlmostEqual(p['effective_observation_age'],.2)

    def test_urgent_navigation_preempts_one_off_auxiliary_when_due(self):
        action=choose_input(auxiliary={'kind':'consumable','key':'t'},view_action=None,navigation_key='s',
            desired_controls={'telegraph':-1,'rudder':0},navigation_due=True,urgent_navigation=True)
        self.assertEqual(action['kind'],'navigation')

    def test_normal_camera_ownership_preserves_movement_opportunity(self):
        action=choose_input(auxiliary=None,view_action={'kind':'camera_track','delta':[1,1]},navigation_key='e',
            desired_controls={'telegraph':2,'rudder':1},navigation_due=True,urgent_navigation=False)
        self.assertEqual(action['kind'],'navigation')

    def test_partial_input_failure_consumes_frame_and_stops_retries(self):
        _,c,d=self.setup_loop()
        class Failing(RecordingIO):
            def key_pulse(self,key,**kwargs):super().key_pulse(key);raise RuntimeError('after insertion')
        io=Failing()
        with self.assertRaisesRegex(RuntimeError,'after insertion'):c.execute(d,io,0)
        self.assertTrue(c.execution_failed);self.assertIsNotNone(c.executed_frame)
        self.assertEqual(c.last_execution_outcome['state'],'failed_input_outcome_unknown')
        with self.assertRaisesRegex(ValueError,'stopped'):c.preview_execution(d,.1)
        self.assertEqual(len(io.actions),1)

    def test_expired_preview_cannot_later_be_dispatched(self):
        _,c,d=self.setup_loop();plan=c.preview_execution(d,0);io=RecordingIO()
        with self.assertRaisesRegex(ValueError,'expired'):c._dispatch_execution(plan,io,3)
        self.assertEqual(io.actions,[])

    def test_refresh_cannot_mix_world_and_frame_game_clocks(self):
        base,c,d=self.setup_loop();frame=copy.deepcopy(base.f);frame['game_clock']+=1
        with self.assertRaisesRegex(ValueError,'context changed'):
            c.preview_execution(d,0,current_world=d['world'],current_frame=frame)

    def test_navigation_invalidates_final_aim_only_after_actual_recorded_dispatch(self):
        _,c,d=self.setup_loop();actor=SimpleNamespace(interrupt=Mock(),on_navigation_input=Mock(),stop=Mock());c.main_executor=actor
        c.preview_execution(d,0);actor.interrupt.assert_not_called();actor.on_navigation_input.assert_not_called()
        RecordingExecutionAdapter(c).submit(d,0);actor.on_navigation_input.assert_called_once_with()
        actor.interrupt.assert_not_called()


if __name__=='__main__':unittest.main()
