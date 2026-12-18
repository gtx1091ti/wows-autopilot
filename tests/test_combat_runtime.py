import copy
import threading
import time
import unittest
from types import SimpleNamespace as NS
from tests.test_main_fire_control import synthetic_frame
from wows_autopilot.combat_runtime import CombatRuntime
from wows_autopilot.main_fire_control import MainLockObservation


class Actor:
    def __init__(self):
        self.moving=False;self.pending=self.candidate=None;self.shots=[];self.max_shots=0
    def synchronize(self,*args):pass
    def interrupt(self,*args):self.moving=False
    def drain_events(self):return []
    def stop(self):pass


class Acquisition:
    def __init__(self):self.trajectory=NS(halt=lambda:None);self.events=[]
    def reset(self):pass


class Input:
    def __init__(self):self.threads=[];self.released=False
    def check(self):self.threads.append(threading.get_ident())
    def aim_step(self,*args):self.threads.append(threading.get_ident())
    def release_all(self):self.released=True


class Controller:
    def __init__(self):
        self.main_executor=Actor();self.started=threading.Event();self.release=threading.Event()
        self.planner_threads=[];self.executed_threads=[];self.executed_options=[];self.ticks=0
        self.weapons=NS(main_lock_decoder=NS(observe=lambda f:MainLockObservation(
            f['session']+'/'+str(f['battle_serial']),f['sequence'],7,'fixture',True)))
    def prepare(self,f,now,now_utc,*,planning_only):
        assert planning_only
        self.planner_threads.append(threading.get_ident())
        if f['sequence']==2:
            self.started.set()
            if not self.release.wait(2):raise RuntimeError('test worker timeout')
        return {'state':'engage','world':NS(source_session=f['session'],battle_serial=f['battle_serial'],game_clock=f['game_clock'],sequence=f['sequence']),
            'focus_id':7,'weapon_preparation':{'view_task':{'weapon':'main','target_id':7},
            'orders':[{'weapon':'main','target_id':7,'expires_at':f['game_clock']+1.5}]}}
    def execute(self,*args,**kwargs):
        self.executed_threads.append(threading.get_ident());self.executed_options.append(kwargs);return None
    def tick_main(self,io,now):self.ticks+=1;io.aim_step(1,0)
    def refresh_main(self,*args,**kwargs):return {'projection_decision':None}


class CombatRuntimeTests(unittest.TestCase):
    def test_manual_control_rejects_a_previous_owner_job_and_requires_new_observation(self):
        from concurrent.futures import Future
        from unittest.mock import Mock
        c=Controller()
        rt=CombatRuntime(c,Acquisition(),'runtime-test',lambda _:None,lambda _:None)
        io=Input()
        self.addCleanup(rt.close,io)
        rt.training_gate=Mock()
        rt.decision={'old':True}
        rt.exchange.pending={'old':True}
        rt.input_handoff={'reason':'observing_camera'}
        c.decision_provider=NS(cached='old',commitment='old')
        job=rt.worker.future=Future()
        rt.pause_for_operator(io)
        self.assertTrue(io.released)
        rt.training_gate.discard_decision.assert_called_once_with()
        self.assertIsNone(rt.exchange.pending)
        self.assertIsNone(rt.decision)
        self.assertFalse(rt.resume_from_operator(17,16))
        self.assertEqual(c.decision_provider.cached,'old')
        job.set_result({'source_frame':15})
        self.assertFalse(rt.resume_from_operator(16,16))
        self.assertTrue(rt.resume_from_operator(18,16))
        self.assertEqual(rt._discard_through_sequence,17)
        self.assertTrue(rt._waiting_for_new_lease)
        self.assertIsNone(rt.worker.future)
        self.assertIsNone(c.decision_provider.cached)
        self.assertIsNone(c.decision_provider.commitment)
        self.assertEqual(rt.input_handoff,{'reason':'observing_camera'})
        self.assertEqual((rt.accepted_decisions,rt.discarded_decisions,rt.viewport_discarded_jobs),(0,0,0))
        self.assertFalse(c.executed_threads)

    def test_helm_scope_cannot_dispatch_view_work(self):
        from unittest.mock import Mock
        c=Controller()
        c.training_gate=Mock(scope=NS(allowed_actions=frozenset({'navigation'})))
        from wows_autopilot.training_execution import ScopedTrainingInput
        io=ScopedTrainingInput(c.training_gate,Input())
        rt=CombatRuntime(c,Acquisition(),'runtime-test',lambda _:None,lambda _:None,allow_navigation=True)
        try:
            f,utc=self.frame(1)
            end=time.monotonic()+1
            while not rt.accepted_decisions and time.monotonic()<end:
                rt.step(f,None,io,now_utc=utc)
                time.sleep(.001)
            self.assertEqual(c.executed_options[-1]['resource_only'],'navigation')
            self.assertEqual(c.ticks,0)
            self.assertIsNone(rt.mode)
        finally:rt.close(io)

    def test_helm_cli_rejects_mixed_scopes_before_loading_plan(self):
        from tools.run_director_training import main
        for args in (['--shots','1'],['--secondary'],['--consumables'],['--full-battle'],
                     ['--torpedo-slot-trial'],['--torpedo-cycle-trial']):
            with self.assertRaisesRegex(ValueError,'helm-only'):
                main(['--execute','--navigation','--helm-only',*args])
    def test_own_destruction_is_observation_only_before_live_input_gate(self):
        from unittest.mock import Mock
        c=Controller();io=Input()
        runtime=CombatRuntime(c,Acquisition(),'runtime-test',lambda _:None,lambda _:None)
        try:
            f,utc=self.frame(1)
            f['own_ship']['health']['health']=0
            f['own_ship']['alive']=False
            runtime.step(f,None,io,now_utc=utc)
            self.assertEqual(runtime.input_handoff['reason'],'own_ship_destroyed')
            self.assertTrue(io.released)
            self.assertFalse(runtime.closed)
            self.assertEqual(runtime.worker.submitted,0)
        finally:runtime.close(io)

    def test_planner_timeout_accepts_next_frame_and_repeated_stale_frame_releases_once(self):
        c=Controller();c.release.set();io=Input();clock=[10.]
        runtime=CombatRuntime(c,Acquisition(),'runtime-test',lambda _:None,lambda _:None,clock=lambda:clock[0])
        runtime.worker.close();submitted=[]
        def timeout():raise TimeoutError('foundation worker response timeout')
        runtime.worker=NS(future=None,poll=timeout,close=lambda:None,
            submit=lambda f,*a,**k:submitted.append(f['sequence']) or True)
        try:
            f,utc=self.frame(1);runtime.step(f,None,io,now_utc=utc)
            runtime.worker.poll=lambda:None
            clock[0]+=1.2
            runtime.step(f,None,io,now_utc=utc);runtime.step(f,None,io,now_utc=utc)
            self.assertTrue(io.released)
            f,utc=self.frame(2);runtime.step(f,None,io,now_utc=utc)
            self.assertEqual(submitted,[1,2])
            self.assertEqual(sum(e['kind']=='full_observation_wait' for e in runtime.events),1)
        finally:runtime.close(io)

    def frame(self,sequence):
        f,utc=synthetic_frame(sequence,100+sequence*.1)
        f['probe_sampling']={'capture_limits':{'id':'runtime-test'}}
        f['components']['global']['camera']=[{'data':{'isBinocular':True,'isAnimating':False}}]
        f['components']['global']['stage']=[{'data':{'width':1920,'height':1080}}]
        f['components']['visible_entities']['7']={'screenPosition':{'behindCamera':False,'position':{'x':960,'y':400}}}
        return f,utc

    def test_rio_execution_consuming_780ms_never_resubmits_the_old_frame(self):
        from datetime import timedelta
        from unittest.mock import Mock
        from wows_autopilot.training_execution import ScopedTrainingInput
        clock=[10.]
        def delay(*args,**kwargs):
            clock[0]+=.780
        c=Controller()
        c.execute=delay
        c.main_executor.pause_for_order_refresh=Mock()
        c.training_gate=Mock(scope=NS(allowed_actions={'navigation'},max_source_age=.75))
        io=ScopedTrainingInput(c.training_gate,Input())
        rt=CombatRuntime(c,Acquisition(),'runtime-test',lambda _:None,lambda _:None,
                         clock=lambda:clock[0],allow_navigation=True)
        self.addCleanup(rt.close,io)
        rt.worker.close()
        submitted=[]
        def done():
            return {'world':rt.world,'focus_id':None,'navigation':{},'weapon_preparation':{}}
        rt.worker=NS(future=None,poll=done,close=lambda:None,last_timing={'source_frame':410},
                     submit=lambda f,*a,**kw:submitted.append(f['sequence']) or True)
        f,stamp=self.frame(411)
        rt.step(f,None,io,now_utc=stamp+timedelta(milliseconds=15))
        self.assertEqual(rt.frame_timing['expired_stage'],'after_execution')
        self.assertAlmostEqual(rt.frame_timing['age_ms'],795,delta=.1)
        self.assertAlmostEqual(rt.frame_timing['execution_ms'],780,delta=.1)
        self.assertEqual(rt.accepted_decisions,1)
        rt.worker.poll=lambda:None
        rt.step(f,None,io,now_utc=stamp+timedelta(milliseconds=800))
        self.assertEqual(submitted,[])
        c.main_executor.pause_for_order_refresh.assert_called_once()
        fresh,utc=self.frame(412)
        rt.step(fresh,None,io,now_utc=utc+timedelta(milliseconds=307))
        self.assertEqual(submitted,[412])
        self.assertEqual(rt.recovered_errors,0)
        self.assertEqual(rt.frame_timing['source_frame'],412)

    def test_expired_planning_input_does_not_discard_the_polling_frame(self):
        from wows_autopilot.observation_expiry import ObservationExpired
        c=Controller();io=Input();submitted=[]
        rt=CombatRuntime(c,Acquisition(),'runtime-test',lambda _:None,lambda _:None)
        self.addCleanup(rt.close,io)
        rt.worker.close()
        def late():
            raise ObservationExpired('planning input already expired')
        rt.worker=NS(future=None,poll=late,close=lambda:None,
                     last_timing={'source_frame':411,'planning_ms':1.25},
                     submit=lambda f,*a,**kw:submitted.append(f['sequence']) or True)
        f,utc=self.frame(412);rt.step(f,None,io,now_utc=utc)
        self.assertEqual(submitted,[412])
        self.assertEqual((rt.recovered_errors,rt.discarded_decisions),(0,1))
        gap,=[e for e in rt.events if e['kind']=='tactical_result_expired']
        self.assertEqual((gap['source_frame'],gap['observed_frame'],gap['consecutive']),(411,412,1))
        self.assertEqual(gap['timing']['planning_ms'],1.25)
        self.assertFalse(c.executed_threads)

    def test_one_unverified_sample_invalidates_input_without_zoom_reset(self):
        from unittest.mock import Mock
        c=Controller()
        decoder=c.weapons.main_lock_decoder.observe
        c.weapons.main_lock_decoder.observe=lambda f:None if f['sequence']==2 else decoder(f)
        acq=Mock();acq.reload_cycle=None;acq.trajectory.key=None;acq.zoom=None
        rt=CombatRuntime(c,acq,'runtime-test',lambda req:None,lambda shot:None,allow_navigation=True)
        rt.worker.close()
        def decision():
            w=rt.world
            return dict(state='engage',world=w,focus_id=7,weapon_preparation={
                'view_task':{'weapon':'main','target_id':7},
                'orders':[{'weapon':'main','target_id':7,'expires_at':w.game_clock+1.5}]})
        rt.worker=NS(poll=decision,future=None,submit=lambda *a:False,close=lambda:None)
        io=Input()
        try:
            for seq in (1,2,3):
                f,utc=self.frame(seq)
                rt.step(f,None,io,now_utc=utc)
                self.assertEqual(rt.mode,'aim')
            self.assertEqual(c.ticks,2)
            self.assertEqual(sum(e['kind']=='scope_confirmation_gap' for e in rt.events),1)
            self.assertEqual(len(c.executed_options),3)
            # Keep tracking the same independently verified lock even if the
            # nameplate remains beyond the viewport or disappears entirely.
            for seq in range(4,10):
                f,utc=self.frame(seq)
                marker=f['components']['visible_entities']['7']['screenPosition']
                if seq<7:marker['position']['x']=3500
                else:marker.pop('position')
                rt.step(f,None,io,now_utc=utc)
                self.assertEqual(rt.mode,'aim')
            self.assertEqual(c.ticks,8)
            self.assertEqual(sum(e['kind']=='scope_confirmation_gap' for e in rt.events),1)
            acq.observe.assert_not_called()
        finally:rt.close(io)

    def test_failed_lock_leaves_helm_running_and_a_new_target_can_acquire_immediately(self):
        from unittest.mock import Mock
        from wows_autopilot.target_acquisition import TargetLockTimeout
        c=Controller();c.weapons.main_lock_decoder.observe=lambda frame:None
        c.main_executor.core=NS(prepare=lambda *a,**k:{'state':'waiting_for_projection'})
        acq=Mock();acq.reload_cycle=None;acq.trajectory.key=None;acq.zoom=None;acq.decision.return_value=None
        acq.observe.side_effect=[TargetLockTimeout('target lock not confirmed after scope capture'),False]
        runtime=CombatRuntime(c,acq,'runtime-test',lambda req:None,lambda shot:None,allow_navigation=True)
        runtime.worker.close();subject=[7]
        def proposal():
            w=runtime.world
            return {'state':'engage','world':w,'focus_id':subject[0],'weapon_preparation':{
                'view_task':{'weapon':'main','target_id':subject[0]},'orders':[
                {'weapon':'main','target_id':subject[0],'expires_at':w.game_clock+1.5}]}}
        runtime.worker=NS(poll=proposal,future=None,submit=lambda *a:False,close=lambda:None)
        io=Input()
        try:
            for seq,target in ((1,7),(2,7),(3,8)):
                subject[0]=target;f,utc=self.frame(seq)
                f['visible_ships'].append(dict(f['visible_ships'][1],uiId=8))
                runtime.step(f,None,io,now_utc=utc)
            self.assertEqual([call.args[2] for call in acq.observe.call_args_list],[7,8])
            self.assertTrue(acq.observe_wide.called)
            self.assertEqual(len(c.executed_options),3)
            self.assertTrue(all(options['allow_navigation'] for options in c.executed_options))
            self.assertTrue(any(e['kind']=='target_lock_deferred' for e in runtime.events))
        finally:runtime.close(io)

    def test_observing_camera_keeps_recording_without_resuming_input(self):
        c=Controller();io=Input();runtime=CombatRuntime(c,Acquisition(),'runtime-test',lambda req:None,lambda shot:None)
        try:
            for seq,observing in ((1,True),(2,True),(3,False)):
                frame,utc=self.frame(seq);frame['components']['global']['camera'][0]['data']['observing']=observing
                runtime.step(frame,None,io,now_utc=utc)
            self.assertEqual(runtime.input_handoff['source_frame'],1)
            self.assertEqual(runtime.world.sequence,3);self.assertEqual(runtime.worker.submitted,0)
            self.assertEqual(sum(e['kind']=='input_owner_released' for e in runtime.events),1)
            self.assertTrue(io.released);self.assertFalse(runtime.closed);self.assertEqual(c.executed_threads,[])
        finally:runtime.close(io)

    def handback_fixture(self,automatic=False):
        c=Controller();io=Input();marker={};submitted=[]
        runtime=CombatRuntime(c,Acquisition(),'runtime-test',lambda req:None,lambda shot:None,
            allow_transient_view_return=automatic,resume_reader=lambda:marker)
        runtime.worker.close()
        runtime.worker=NS(future=None,poll=lambda:None,close=lambda:None,
            submit=lambda f,*a,**kw:submitted.append(f['sequence']) or True)
        self.addCleanup(runtime.close,io)
        def feed(seq,observing,vehicle=23,animating=False):
            f,utc=self.frame(seq)
            f['own_ship']['status']={'vehicle_id':23}
            f['components']['global']['camera'][0]['data'].update(
                observing=observing,observedShipId=vehicle,isTactical=False,isAnimating=animating)
            runtime.step(f,None,io,now_utc=utc)
        return runtime,submitted,marker,feed

    def test_single_frame_own_view_pause_replans_after_two_clear_frames(self):
        r,submitted,_,feed=self.handback_fixture(True)
        feed(182,False);feed(183,True);feed(184,False)
        self.assertEqual(submitted,[182])
        feed(185,False)
        self.assertIsNone(r.input_handoff)
        self.assertEqual(submitted,[182,185])
        self.assertEqual(r._discard_through_sequence,184)
        self.assertEqual(r.recovered_errors,0)

    def test_explicit_handback_during_own_look_restores_helm_then_fresh_weapon_plan(self):
        # Libertad 1285..1384. Without an explicit Insert the ordinary handoff
        # rules below must continue to reject a prolonged observer session.
        r,submitted,_,feed=self.handback_fixture(True)
        r.allow_navigation=True;r.allow_auxiliary=True
        feed(990,False)
        r.pause_for_operator(Input())
        self.assertTrue(r.resume_from_operator(1285,1284))
        feed(1285,True)
        self.assertEqual(submitted,[990,1285])
        self.assertTrue(r._operator_helm_only)
        def proposal():
            return r.controller.prepare(r.frame,0,None,planning_only=True)
        r.worker.poll=proposal
        for n in range(1286,1382):feed(n,True)
        feed(1382,False,animating=True)
        feed(1383,False,animating=True)
        feed(1384,False)
        self.assertEqual(len(r.controller.executed_options),99)
        for opt in r.controller.executed_options:
            self.assertTrue(opt['navigation_only'] and opt['allow_navigation'])
            self.assertFalse(opt['allow_secondary_lock'] or opt['allow_auxiliary'])
        self.assertEqual(r.controller.ticks,0)
        stale=proposal()
        r.worker.poll=lambda:stale
        feed(1385,False)
        self.assertFalse(r._operator_helm_only)
        self.assertIsNone(r.decision)
        self.assertEqual(r._discard_through_sequence,1384)
        r.worker.poll=proposal
        feed(1386,False)
        self.assertTrue(r.controller.executed_options[-1]['allow_auxiliary'])
        self.assertFalse(r.controller.executed_options[-1]['navigation_only'])
        self.assertIsNone(r.input_handoff)
        self.assertEqual(r.recovered_errors,0)

    def test_operator_handback_covers_next_own_look_but_never_a_foreign_view(self):
        r,submitted,_,feed=self.handback_fixture(True)
        feed(1,False)
        r.pause_for_operator(Input())
        self.assertTrue(r.resume_from_operator(4,3))
        feed(4,True)
        feed(5,True,24)
        feed(6,False);feed(7,False)
        self.assertEqual(submitted,[1,4])
        self.assertFalse(r._operator_helm_only)
        r.pause_for_operator(Input())
        self.assertTrue(r.resume_from_operator(10,9))
        feed(10,False)
        self.assertIsNone(r.input_handoff)
        feed(11,True);feed(12,True)
        self.assertEqual(submitted,[1,4,10,11,12])
        self.assertTrue(r._operator_helm_only)
        feed(13,False);feed(14,False)
        self.assertFalse(r._operator_helm_only)
        feed(15,True,24)
        self.assertEqual(r.input_handoff['source_frame'],15)
        self.assertIsNone(r._returned_vehicle)

    def test_greece_single_frame_free_look_waits_for_animation_to_end(self):
        r,submitted,_,feed=self.handback_fixture(True)
        feed(182,False);feed(183,True,animating=True);feed(184,False,animating=True)
        feed(185,False)
        self.assertEqual(submitted,[182])
        feed(186,False)
        self.assertEqual(submitted,[182,186])
        self.assertEqual(r.events[-1]['reason'],'transient_own_view')

    def test_foreign_view_needs_fresh_explicit_return_for_same_handoff(self):
        r,submitted,marker,feed=self.handback_fixture(True)
        feed(1,True,24);feed(2,False);feed(3,False)
        self.assertFalse(submitted)
        marker.update(capture_id='different',context=list(r.context),handoff_frame=1,requested_frame=3)
        feed(4,False)
        self.assertFalse(submitted)
        marker['capture_id']='runtime-test'
        feed(5,False)
        self.assertEqual(submitted,[5])
        feed(6,True);feed(7,True);feed(8,False);feed(9,False)
        self.assertEqual(submitted,[5])
        marker.update(handoff_frame=6,requested_frame=9)
        feed(31,False)
        self.assertEqual(submitted,[5])

    def test_motion_is_observed_on_all_frames_during_a_long_tactical_job(self):
        from unittest.mock import Mock
        c=Controller();c.motion=Mock();c.motion.sample.side_effect=lambda w:(w.sequence,w.game_clock)
        runtime=CombatRuntime(c,Acquisition(),'runtime-test',lambda req:None,lambda shot:None)
        runtime.worker.close();received=[]
        runtime.worker=NS(future=None,poll=lambda:None,close=lambda:None,
            submit=lambda f,now,utc,sample:received.append(sample) or True)
        io=Input()
        try:
            for seq in range(1,8):
                frame,utc=self.frame(seq);frame['game_clock']=100.+seq*.505
                runtime.worker.future=object() if 1<seq<7 else None
                runtime.step(frame,None,io,now_utc=utc)
            self.assertEqual([args.args[0].sequence for args in c.motion.sample.call_args_list],list(range(1,8)))
            self.assertEqual([seq for seq,_ in received],[1,7]);self.assertGreater(received[1][1]-received[0][1],2.)
        finally:runtime.close(io)

    def test_short_operator_pause_cannot_execute_a_plan_from_before_takeover(self):
        c=Controller()
        io=Input()
        rt=CombatRuntime(c,Acquisition(),'runtime-test',lambda _:None,lambda _:None,allow_navigation=True)
        executed=[]
        c.execute=lambda plan,*args,**kwargs:executed.append(plan['world'].sequence)
        try:
            frame,utc=self.frame(2)
            rt.step(frame,None,io,now_utc=utc)
            self.assertTrue(c.started.wait(1))
            rt.pause_for_operator(io)
            self.assertFalse(rt.resume_from_operator(3,2))
            c.release.set()
            rt.worker.future.result(timeout=1)
            self.assertTrue(rt.resume_from_operator(4,3))
            frame,utc=self.frame(4)
            rt.step(frame,None,io,now_utc=utc)
            self.assertFalse(executed)
            rt.worker.future.result(timeout=1)
            rt.step(frame,None,io,now_utc=utc)
            self.assertEqual(executed,[4])
            self.assertEqual((rt.accepted_decisions,rt.discarded_decisions),(1,0))
        finally:
            c.release.set()
            rt.close(io)

    def test_slow_planning_does_not_own_input_or_block_fast_ticks(self):
        c=Controller();io=Input();runtime=CombatRuntime(c,Acquisition(),'runtime-test',lambda _:None,lambda _:None,allow_navigation=True)
        try:
            f,utc=self.frame(1)
            runtime.step(f,None,io,now_utc=utc)
            deadline=time.monotonic()+1
            while runtime.accepted_decisions<1 and time.monotonic()<deadline:
                runtime.step(f,None,io,now_utc=utc);time.sleep(.001)
            self.assertEqual(runtime.accepted_decisions,1)
            f,utc=self.frame(2);runtime.step(f,None,io,now_utc=utc)
            self.assertTrue(c.started.wait(1))
            before=c.ticks
            for _ in range(20):runtime.step(f,None,io,now_utc=utc);time.sleep(.001)
            self.assertGreaterEqual(c.ticks-before,20)
            self.assertFalse(runtime.worker.future.done())
            self.assertEqual(set(io.threads),{threading.get_ident()})
            self.assertTrue(all(t!=threading.get_ident() for t in c.planner_threads))
            self.assertEqual(set(c.executed_threads),{threading.get_ident()})
        finally:
            c.release.set();runtime.close(io)
        self.assertTrue(io.released)

    def test_two_planner_results_on_one_latest_frame_do_not_dispatch_twice(self):
        c=Controller();io=Input();runtime=CombatRuntime(c,Acquisition(),'runtime-test',lambda _:None,lambda _:None,
            allow_navigation=True)
        runtime.worker.close();polled=[-1,0]
        def poll():
            if not polled:return None
            offset=polled.pop(0);w=runtime.world
            source=NS(source_session=w.source_session,battle_serial=w.battle_serial,
                game_clock=w.game_clock+offset*.1,sequence=w.sequence+offset)
            return {'state':'engage','world':source,'weapon_preparation':{'view_task':{'weapon':'main','target_id':7},
                'orders':[{'weapon':'main','target_id':7,'expires_at':w.game_clock+1.5}]}}
        runtime.worker=NS(future=None,poll=poll,submit=lambda *a:False,close=lambda:None)
        calls=[]
        def execute(*args,**kwargs):
            w=kwargs['current_world'];identity=(w.source_session,w.battle_serial,w.sequence)
            self.assertNotEqual(getattr(c,'executed_frame',None),identity)
            c.executed_frame=identity;calls.append(identity)
            return {'kind':'navigation','key':'w'}
        c.execute=execute
        try:
            frame,utc=self.frame(3)
            runtime.step(frame,None,io,now_utc=utc)
            runtime.step(frame,None,io,now_utc=utc)
            self.assertEqual(runtime.accepted_decisions,2)
            self.assertEqual(len(calls),1)
            self.assertGreaterEqual(c.ticks,2)
            decisions=[e for e in runtime.events if e['kind']=='tactical_decision']
            self.assertFalse(decisions[0]['discrete_input_deferred_already_consumed_frame'])
            self.assertTrue(decisions[1]['discrete_input_deferred_already_consumed_frame'])
        finally:runtime.close(io)

    def test_caller_frame_is_not_mutable_worker_input(self):
        c=Controller();io=Input();runtime=CombatRuntime(c,Acquisition(),'runtime-test',lambda _:None,lambda _:None)
        try:
            f,utc=self.frame(2);runtime.step(f,None,io,now_utc=utc)
            self.assertTrue(c.started.wait(1))
            f['session']='changed-after-submit'
            c.release.set()
            result=runtime.worker.future.result(timeout=1)
            self.assertEqual(result['world'].source_session,'test')
        finally:c.release.set();runtime.close(io)

    def test_input_owner_cannot_be_changed_by_second_thread(self):
        c=Controller();io=Input();runtime=CombatRuntime(c,Acquisition(),'runtime-test',lambda _:None,lambda _:None)
        try:
            runtime.owner=threading.get_ident()+1
            with self.assertRaisesRegex(RuntimeError,'another input thread'):
                runtime.step(None,None,io)
            self.assertEqual(io.threads,[])
        finally:runtime.owner=threading.get_ident();runtime.close(io)

    def test_ordinary_navigation_keeps_hull_timing_while_camera_is_moving(self):
        c=Controller();io=Input();runtime=CombatRuntime(c,Acquisition(),'runtime-test',lambda _:None,lambda _:None,allow_navigation=True)
        try:
            f,utc=self.frame(1);runtime.step(f,None,io,now_utc=utc)
            deadline=time.monotonic()+1
            while runtime.accepted_decisions<1 and time.monotonic()<deadline:
                runtime.step(f,None,io,now_utc=utc);time.sleep(.001)
            c.main_executor.moving=True
            f,utc=self.frame(2);runtime.step(f,None,io,now_utc=utc)
            self.assertTrue(c.started.wait(1));c.release.set()
            deadline=time.monotonic()+1
            while runtime.accepted_decisions<2 and time.monotonic()<deadline:
                runtime.step(f,None,io,now_utc=utc);time.sleep(.001)
            self.assertTrue(c.executed_options[-1]['allow_navigation'])
            self.assertFalse(c.executed_options[-1]['allow_secondary_lock'])
            self.assertTrue(c.main_executor.moving)
            self.assertFalse(any(e.get('ordinary_navigation_deferred_for_camera') for e in runtime.events))
            self.assertTrue(any(e.get('navigation_camera_coexistence') for e in runtime.events))
        finally:c.release.set();runtime.close(io)

    def test_live_range_observer_runs_on_each_new_frame_in_input_owner_only(self):
        c=Controller();seen=[];io=Input()
        c.observe_live_weapon_ranges=lambda w,f,now:seen.append((w.sequence,threading.get_ident(),now))
        runtime=CombatRuntime(c,Acquisition(),'runtime-test',lambda _:None,lambda _:None)
        try:
            f,utc=self.frame(2);runtime.step(f,None,io,now_utc=utc)
            self.assertTrue(c.started.wait(1))
            runtime.step(f,None,io,now_utc=utc)
            f,utc=self.frame(3);runtime.step(f,None,io,now_utc=utc)
            self.assertEqual([row[0] for row in seen],[2,3])
            self.assertEqual({row[1] for row in seen},{threading.get_ident()})
        finally:c.release.set();runtime.close(io)

    def test_urgent_navigation_is_not_deferred_by_camera(self):
        c=Controller();io=Input();runtime=CombatRuntime(c,Acquisition(),'runtime-test',lambda _:None,lambda _:None,allow_navigation=True)
        try:
            f,utc=self.frame(1);runtime.step(f,None,io,now_utc=utc)
            deadline=time.monotonic()+1
            while runtime.accepted_decisions<1 and time.monotonic()<deadline:
                runtime.step(f,None,io,now_utc=utc);time.sleep(.001)
            c.main_executor.moving=True
            f,utc=self.frame(2);runtime.step(f,None,io,now_utc=utc)
            self.assertTrue(c.started.wait(1));c.release.set()
            result=runtime.worker.future.result(timeout=1)
            result['navigation']={'risks':{'torpedo':1}}
            runtime.step(f,None,io,now_utc=utc)
            self.assertTrue(c.executed_options[-1]['allow_navigation'])
        finally:c.release.set();runtime.close(io)

    def test_acquisition_uses_six_point_probe_and_hands_motion_to_first_locked_aim(self):
        from dataclasses import replace
        from tests.test_structured_main_aim import StructuredMainAimTests
        from tests.test_projection_geometry import ProjectionGeometryTests
        from wows_autopilot.main_weapon_executor import MainWeaponExecutor
        from wows_autopilot.target_acquisition import TargetAcquisition
        fixture=StructuredMainAimTests();fixture.setUp()
        clock=[0.];captured=[];body_replies=[];prepared=[]
        c=Controller();c.main_executor=MainWeaponExecutor(fixture.core,clock=lambda:clock[0])
        acq=TargetAcquisition(fixture.core.models,{},.1381)
        # Synthetic camera mode is supplied by this test, never an OS input.
        acq.tick=lambda *args:None
        acq.observe=lambda w,f,t,r,*args:body_replies.append(r) if r else None
        def refresh(decision,world,frame,reply,now,**kwargs):
            p=fixture.core.prepare(world,frame,7,reply,c.weapons.main_lock_decoder.observe(frame),5.,now)
            if reply:
                prepared.append(p)
                c.main_executor.observe(p,world,frame,{'ui_ready_and_aimed_gun_ids':[]},reply['projection_tick'],now,
                    anchor_game=now,anchor_monotonic=clock[0],allow_final=False)
            return p
        c.refresh_main=refresh;c.tick_main=lambda *args:None
        runtime=CombatRuntime(c,acq,'runtime-test',captured.append,lambda _:None,clock=lambda:clock[0])
        runtime.worker.close()
        runtime.worker=NS(future=None,submit=lambda *args:False,close=lambda:None,
            poll=lambda:{'state':'engage','world':runtime.world,'weapon_preparation':{
                'view_task':{'weapon':'main','target_id':7},
                'orders':[{'weapon':'main','target_id':7,'expires_at':runtime.world.game_clock+1.5}]}})
        runtime.builder=NS(build=lambda *args:fixture.world)
        io=Input()
        try:
            for n in range(34):
                fixture.sample(n);clock[0]=n*.1
                fixture.world=replace(fixture.world,ships=tuple(replace(s,screen_xy=(980.,540.),heading_degrees=0.)
                    if not s.own else s for s in fixture.world.ships))
                frame=fixture.frame;wide=n<31
                frame['probe_sampling']={'capture_limits':{'id':'runtime-test'}}
                frame['components']['global'].update(camera=[{'data':{'isBinocular':not wide,'isAnimating':False}}],
                    stage=[{'data':{'width':1920,'height':1080}}])
                packet=None
                if runtime.exchange.pending:
                    request=runtime.exchange.pending['request']
                    projection,_,_=ProjectionGeometryTests().fixture(fov=1.24 if wide else .1381)
                    requested={p['name']:p['position'] for p in request['points']}
                    for point in projection['points']:
                        for axis in ('x','y','z'):
                            self.assertAlmostEqual(point['world_position_native'][axis],requested[point['name']][axis])
                        point['world_position_native']=requested[point['name']]
                    projection.update(request_id=request['request_id'],state='projected_observations',projection_game_clock=fixture.now)
                    projection['target_reference'].update(read_finished_game_clock=fixture.now,map_position={'yaw':0.})
                    projection['target_reference']['camera']['isBinocular']=not wide
                    packet={'capture_id':'runtime-test','session':'test','battle_serial':1,
                        'projection_tick':n,'game_clock':fixture.now,'projection':projection}
                runtime.step(frame,packet,io)
            self.assertTrue(captured)
            self.assertTrue(all(len(r['points'])==6 and r['target_reference_ui_id']==7 for r in captured))
            self.assertTrue(body_replies)
            self.assertEqual(body_replies[0]['projection']['points'][0]['name'],'body')
            self.assertEqual(prepared[0]['state'],'structured_aim_ready')
            self.assertGreaterEqual(prepared[0]['motion']['history_span_s'],2.)
            aims=[e for e in c.main_executor.events if e['kind']=='aim']
            self.assertEqual(aims[0]['lead']['aim_part'],'mid_upper_hull')
            self.assertFalse(aims[0]['lead']['final'])
        finally:runtime.close(io)
