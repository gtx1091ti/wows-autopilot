"""Camera phase wiring with a recording actuator; no native input backend."""
import json
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

from tests import test_combat_runtime as fixtures
from wows_autopilot.combat_runtime import CombatRuntime
from wows_autopilot.reload_view_cycle import ReloadViewCycle


class CoarseAcquisition:
    def __init__(self):
        self.reload_cycle=ReloadViewCycle(27.,5.)
        self.trajectory=NS(key=None)
        self.zoom=None;self.events=[];self.wide_calls=[];self.normal_calls=[]
    def reset(self):self.trajectory.key=None;self.zoom=None
    def bind(self,*args):pass
    def tick(self,*args):pass
    def decision(self,world,frame,target,now):
        return {'target_id':target,'source_frame':world.sequence,'points':{'body':(0.,0.,0.)}}
    def observe_wide(self,*args):self.wide_calls.append(args[2])
    def observe(self,*args):self.normal_calls.append(args[2])


class ReloadViewRuntimeTests(unittest.TestCase):
    def test_partial_reload_camera_only_uses_fresh_same_target_preview(self):
        from wows_autopilot.combat_runtime import camera_view_status
        status=dict(phase='scope_preaim',wide_reload=False,reason='available_unfired_guns',
                    remaining_seconds=14.46,preaim_seconds=7.)
        row=dict(target='43937',cameraNow={'blocked':True})
        proposal=dict(issuedAt=10.,expiresAt=12.,strategy=dict(currentLineReview=[row]))
        check=lambda target,now,s=status:camera_view_status(s,proposal,target,now)
        result=check(43937,10.3)
        self.assertTrue(result['wide_reload'])
        self.assertEqual(result['reason'],'early_view_behind_terrain')
        self.assertFalse(status['wide_reload'])
        for target,now in ((43938,10.3),(43937,9.9),(43937,11.51)):
            self.assertIs(check(target,now),status)
        for fields in (dict(reason='actual_shot_guns_ready'),dict(remaining_seconds=7.),
                       dict(remaining_seconds=None)):
            s=dict(status,**fields)
            self.assertIs(check(43937,10.4,s),s)
        row['cameraNow']['blocked']=False
        self.assertIs(check(43937,10.5),status)
        del row['cameraNow']
        self.assertIs(check(43937,10.6),status)

    def test_missing_zoom_ack_keeps_helm_dispatch_and_preaim_recovers(self):
        from wows_autopilot.target_acquisition import TargetAcquisition
        f=self.fixture();f.runtime.allow_navigation=True
        camera=TargetAcquisition({}, {}, .138)
        f.io.key_pulse=Mock()
        def wide(world,frame,target,reply,io,game,now,align_pitch=False):
            return camera.return_to_wide(frame['components']['global']['camera'][0]['data'],io,now,'reload',world.sequence)
        f.acq.observe_wide=wide
        self.step(f,1);self.shot(f)
        for seq in range(2,35):self.step(f,seq,binocular=True)
        self.assertGreaterEqual(f.io.key_pulse.call_count,2)
        self.assertGreaterEqual(len(f.c.executed_threads),30)
        self.assertFalse(f.io.released)
        self.step(f,35,binocular=False)
        self.assertIsNone(camera.zoom)
        self.step(f,223,binocular=False)
        self.assertTrue(f.acq.normal_calls)
        self.assertFalse(f.runtime.closed)

    def fixture(self):
        c=fixtures.Controller();c.release.set()
        c.weapons.ui_schema=json.loads((Path(__file__).resolve().parents[1]/'assets/ui/13699633/weapon-ui-schema.json').read_text())
        feedback=[];preparations=[]
        c.main_executor.observe_frame=lambda world,frame,ui,now:feedback.append((world.sequence,now))
        def prepare(*args,**kwargs):
            self.assertIs(kwargs.get('observe_only'),True)
            preparations.append(kwargs)
            return {'state':'acquisition_motion_ready','projection_decision':None}
        c.main_executor.core=NS(prepare=prepare,make_lead=Mock(side_effect=AssertionError('ballistic preaim during reload')))
        c.commit_main=Mock(side_effect=AssertionError('fire during wide reload'))
        acq=CoarseAcquisition();io=fixtures.Input();clock=[0.];requests=[]
        runtime=CombatRuntime(c,acq,'runtime-test',requests.append,lambda _:None,
            allow_fire=True,clock=lambda:clock[0])
        runtime.worker.close();last=[None]
        def poll():
            w=runtime.world
            if w is None or last[0]==w.sequence:return None
            last[0]=w.sequence
            return {'state':'engage','world':w,'focus_id':7,'weapon_preparation':{
                'view_task':{'weapon':'main','target_id':7},
                'orders':[{'weapon':'main','target_id':7,'expires_at':w.game_clock+1.5}]}}
        runtime.worker=NS(future=None,poll=poll,submit=lambda *a:False,close=lambda:None)
        self.addCleanup(runtime.close,io)
        return NS(c=c,acq=acq,io=io,clock=clock,runtime=runtime,feedback=feedback,
                  preparations=preparations,requests=requests)

    def step(self,f,seq,*,binocular=True):
        frame,utc=fixtures.CombatRuntimeTests().frame(seq)
        frame['components']['global']['camera'][0]['data']['isBinocular']=binocular
        f.clock[0]=seq*.1
        f.runtime.step(frame,None,f.io,now_utc=utc)
        return frame

    def shot(self,f,inserted=True):
        w=f.runtime.world
        f.c.main_executor.shots.append({'number':1,'context':(w.source_session,w.battle_serial),
            'input_game_clock':w.game_clock,'input_inserted':inserted,'aimed_ready_guns_before':[0]})

    def test_loss_of_contact_watches_sector_then_yields_to_visible_target(self):
        f=self.fixture()
        original=f.runtime.worker.poll
        f.acq.watch_bearing=Mock()
        def lost():
            d=original()
            d.update(focus_id=None,foundation={'proposal':{'issuedAt':d['world'].game_clock,
                'expiresAt':d['world'].game_clock+1.5,'strategy':{'watchBearing':{'heading':291}}}})
            d['weapon_preparation']={'view_task':None,'orders':[{'weapon':'main','target_id':None,
                'action':'hold','expires_at':d['world'].game_clock+1.5}]}
            return d
        f.runtime.worker.poll=lost
        self.step(f,1)
        self.assertEqual(f.runtime.mode,'travel_wide')
        self.assertEqual(f.acq.watch_bearing.call_args.args[1],291)
        self.assertEqual(f.requests,[])
        f.c.commit_main.assert_not_called()
        f.runtime.worker.poll=original
        self.step(f,2,binocular=False)
        self.assertNotEqual(f.runtime.mode,'travel_wide')
        f.acq.watch_bearing.assert_called_once()

    def test_wide_phase_keeps_full_frame_feedback_and_only_passive_motion(self):
        f=self.fixture();self.step(f,1);ticks=f.c.ticks;self.shot(f)
        f.c.main_executor.candidate=object()
        self.step(f,2)
        self.assertEqual(f.runtime.mode,'wide_reload')
        self.step(f,80,binocular=False)  # A delayed impact window while still reloading.
        self.assertEqual([row[0] for row in f.feedback],[1,2,80])
        self.assertEqual(f.c.ticks,ticks)
        self.assertFalse(f.preparations)
        self.assertIsNone(f.runtime.observation_subject)
        self.assertTrue(f.acq.wide_calls)
        f.c.commit_main.assert_not_called()
        f.c.main_executor.core.make_lead.assert_not_called()

    def test_unconfirmed_secondary_never_reopens_wide_during_main_observation(self):
        f=self.fixture()
        original=f.runtime.worker.poll
        f.runtime.allow_auxiliary=True
        def priority():
            d=original();t=d['world'].game_clock
            d['foundation']={'proposal':{'issuedAt':t,'expiresAt':t+1.5,'tactical':{'target':'7'}}}
            d['weapon_preparation']['orders'].append({'weapon':'secondary','action':'priority_lock',
                'target_id':7,'expires_at':t+1.5})
            return d
        f.runtime.worker.poll=priority
        for i in (1,2,46,81,82,126,161,241,321):
            self.step(f,i)
            self.assertEqual(f.runtime.mode,'aim')
        self.assertEqual(f.acq.wide_calls,[])
        self.assertEqual(f.runtime.recovered_errors,0)

    def test_wide_warmup_increases_only_selected_contact_observation_rate(self):
        f=self.fixture()
        self.step(f,1);self.shot(f)
        rt=f.runtime
        rt._accept_projection=lambda *a:None
        rt.exchange=NS(pending=None,request=lambda w,d,t:d)
        rt.actor.core.prepare=Mock(return_value=dict(state='waiting_for_new_projection',
            projection_decision=dict(target_id=7,include_target_reference=True)))
        rt.allow_auxiliary=False
        for active,expected in ((False,.4),(True,0.)):
            rt._select_observation((*rt.context,7) if active else None,rt.world.game_clock,'test')
            rt.reload_status=dict(wide_reload=True,remaining_seconds=6. if active else 20.)
            rt._next_reload_projection=0.
            rt._track_reload_wide(7,None,f.io,rt.world.game_clock,True)
            self.assertAlmostEqual(rt._next_reload_projection-f.clock[0],expected)
            self.assertEqual(bool(f.requests[-1].get('include_target_reference')),active)
            if active:self.assertTrue(rt.actor.core.prepare.call_args.kwargs['observe_only'])
            else:rt.actor.core.prepare.assert_not_called()
        f.c.commit_main.assert_not_called()
        rt.actor.core.make_lead.assert_not_called()

    def test_observation_window_needs_the_same_near_ready_turret(self):
        from wows_autopilot.combat_runtime import can_start_tracking
        world=NS(sequence=10,ships=[NS(own=True,metric_xz_km=(0.,0.))])
        target=NS(metric_xz_km=(0.,5.))
        frame={'components':{'global':{'gun':[{'data':dict(type=0,id=0,yaw=.04)},
            {'data':dict(type=0,id=256,yaw=1.8)}]}}}
        ui=dict(source_frame=10,state='decoded_ui_observation',guns=[dict(ui_gun_id=i,state_name='RELOAD') for i in [0,256]])
        reload=dict(unit_semantics_verified=True,source_frame=10,remaining_seconds_by_gun={0:25.,256:3.})
        status=dict(wide_reload=True,remaining_seconds=6.,preaim_seconds=5.)
        def ready():return can_start_tracking(world,frame,target,status,ui,reload)
        self.assertFalse(ready())
        self.assertFalse(can_start_tracking(world,frame,target,{},None,None))
        reload['remaining_seconds_by_gun'][0]=6.
        self.assertTrue(ready())
        status['remaining_seconds']=20.
        self.assertFalse(ready())
        status.update(wide_reload=False,remaining_seconds=0.)
        ui['guns'][0]['state_name']='READY'
        self.assertTrue(ready())

    def test_held_main_keeps_wide_camera_on_selected_secondary_contact(self):
        f=self.fixture()
        def held():
            w=f.runtime.world
            return {'state':'engage','world':w,'focus_id':None,
                'foundation':{'proposal':{'issuedAt':w.game_clock,'expiresAt':w.game_clock+1.5,'tactical':{'target':'7'}}},
                'weapon_preparation':{'view_task':None,'orders':[
                    {'weapon':'main','action':'hold','target_id':None,'expires_at':w.game_clock+1.5},
                    {'weapon':'secondary','action':'priority_lock','target_id':7,'expires_at':w.game_clock+1.5}]}}
        f.runtime.worker.poll=held
        self.step(f,1,binocular=False)
        self.assertEqual(f.acq.wide_calls,[7])
        self.assertEqual(f.acq.normal_calls,[])
        f.c.commit_main.assert_not_called()

    def test_he_confirmation_blocks_shot_but_not_wide_target_acquisition(self):
        from wows_autopilot.training_execution import ScopedTrainingInput
        f=self.fixture()
        gate=f.runtime.training_gate=f.c.training_gate=Mock()
        gate.scope=NS(max_source_age=.75,budget=dict(limits=dict(main_he_keys=6),reserved=dict(main_he_keys=4)))
        gate.current.return_value=True
        f.io=Mock(spec=ScopedTrainingInput)
        f.io.gate=gate
        f.c.feedback=NS(last_helm_ack_frame=24)
        f.c.main_executor.core.ammo_id=123
        selector=f.runtime.main_shell=Mock(status='he_not_confirmed',he_id=234)
        selector.update.return_value=False
        self.step(f,1,binocular=False)
        self.assertEqual(f.acq.wide_calls,[7])
        self.assertFalse(f.acq.normal_calls)
        self.assertEqual(selector.update.call_args.kwargs['helm_ack_frame'],24)
        f.c.commit_main.assert_not_called()
        selector.status='awaiting_battery'
        self.step(f,2,binocular=False)
        self.assertEqual(f.acq.wide_calls,[7])
        self.assertFalse(f.acq.normal_calls)
        selector.status='he_selected'
        selector.update.return_value=True
        self.step(f,3,binocular=False)
        self.assertFalse(f.acq.normal_calls)  # trajectory still belongs to AP
        f.c.main_executor.core.ammo_id=selector.he_id
        self.step(f,4,binocular=False)
        self.assertNotEqual(f.runtime.mode,'wide_reload')

    def test_delayed_reset_preserves_only_the_new_bank_request_on_the_same_contact(self):
        # Withdrawal 6. #11 acknowledged after the placement for #12.
        for state in ('after','before','different','not_timed','wide','future'):
            with self.subTest(state=state):
                f=self.fixture()
                rt=f.runtime
                subject=('sea',1,7)
                rt.actor.shots.append(dict(context=subject[:2],target_id=7,number=11,
                    input_game_clock=10.,last_input_game_clock=10.052,
                    timed_salvo={} if state=='not_timed' else {'guns':{'512':3}}))
                rt.observation_subject=subject
                rt.reload_view.cycle={'shot':('sea',1,11),'estimate':18. if state=='wide' else 2.6334}
                req=dict(context=('sea',1,8) if state=='different' else subject,
                         issued_at={'before':10.01,'future':10.3}.get(state,10.15))
                rt.exchange.pending=req
                rt._shot_observation(10.29)
                self.assertIs(rt.exchange.pending,req if state=='after' else None)

    def test_uninserted_reservation_does_not_switch_view(self):
        f=self.fixture();self.step(f,1);self.shot(f,inserted=False)
        ticks=f.c.ticks;self.step(f,2)
        self.assertNotEqual(f.runtime.mode,'wide_reload')
        self.assertGreater(f.c.ticks,ticks)
        self.assertEqual(f.acq.wide_calls,[])

    def test_order_gap_can_request_measurement_without_camera_or_fire(self):
        f=self.fixture();self.step(f,1)
        before=len(f.requests)
        f.runtime.exchange.pending=None
        f.c.main_executor.core.prepare=lambda *a,**kw:(
            {'projection_decision':{'points':{'p0':(0.,0.,0.)},'target_id':7,'source_frame':1,'include_target_reference':True}}
            if kw.get('observe_only') is True else self.fail('expected passive observation'))
        f.runtime._observe_during_order_gap(None,f.runtime.world.game_clock,True)
        self.assertEqual(len(f.requests),before+1)
        self.assertEqual(f.requests[-1]['target_reference_ui_id'],7)
        f.c.commit_main.assert_not_called()

    def test_navigation_camera_reset_does_not_restart_reload_and_preaim_resumes(self):
        f=self.fixture();self.step(f,1);self.shot(f);self.step(f,2)
        shot_time=f.acq.reload_cycle.cycle['shot_at']
        f.c.main_executor.interrupt('navigation input');f.acq.reset();f.runtime.mode=None
        self.step(f,100,binocular=False)
        self.assertEqual(f.acq.reload_cycle.cycle['shot_at'],shot_time)
        self.assertEqual(f.runtime.mode,'wide_reload')
        self.step(f,223,binocular=False)
        self.assertEqual(f.runtime.reload_status['reason'],'estimated_preaim_window')
        self.assertEqual(f.runtime.mode,'acquire')
        self.assertTrue(f.acq.normal_calls)


if __name__=='__main__':unittest.main()
