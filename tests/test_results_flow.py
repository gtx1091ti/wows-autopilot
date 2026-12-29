"""Replay a real final screen, with synthetic buttons and a recording input owner."""
from copy import deepcopy
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from tools.leave_dead_battle import request_again, open_spectator_menu, finish_in_port
from wows_autopilot.continuation import Continuation, request_record, review_results, review_terminal, review_open_exit
from wows_autopilot.port_observation import inspect_continuation, inspect_port


class ResultsFlowTests(unittest.TestCase):
    def setUp(self):
        self.base=json.loads((Path(__file__).parent/'fixtures/port-results-13699633.json').read_bytes())
        record=next(c for c in self.base['changes'] if c['seq']==323)
        self.first=dict(self.base,changes=[record],seq=323,at=record['at'])
        self.second=dict(self.first,seq=324,at=self.first['at']+.55)
        self.now=self.second['at']+.1
        self.button=('继续战斗！',(1400,910))
        self.lines=[('回到港口',(1100,910)),self.button]
        self.read=Mock(return_value=self.lines)
        self.clicked=Mock()
        self.log=StringIO()

    def state(self,s):
        return s,inspect_continuation(s,session=s['session'],build='13699633',now=s['at'])

    def act(self,second=None):
        return request_again(self.read,Mock(side_effect=[self.first,second or self.second]),self.clicked,
                             clock=lambda:self.now,pause=lambda _:None,output=self.log)

    def test_receipt_keeps_quit_and_needs_next_shown(self):
        self.assertTrue(review_results(self.state(self.first),serial=1,now=self.now,build='13699633'))
        self.assertEqual(self.act(),'requested')
        self.clicked.assert_called_once_with(self.button[1])
        c=Continuation.from_log(self.log.getvalue(),('client',1),100)
        self.assertEqual(self.state(c.before)[1]['phase'],'results')
        self.assertEqual(c.before['transitions'],self.first['transitions'][-1:])
        after=dict(self.second,seq=332,battle_serial=2,at=self.now+3,in_battle=True)
        state=dict(session='client',battle_seq=2,in_battle=True,at=after['at'])
        flow=Mock(build='13699633')
        flow.read.return_value=(after,{})
        self.assertEqual(c.poll(state,flow,now=after['at'],monotonic=4),'waiting')
        after['transitions']=[dict(kind='shown',serial=2,at=self.now+2)]
        self.assertEqual(c.poll(state,flow,now=after['at'],monotonic=4),'shown_by_both')

    def test_cross_match_replay_no_ack_at_loading_or_at_battle_window(self):
        # The live pair went through port. Simulate an earlier "continue"
        # intent to check the time ordering, never infer a real direct click.
        history=json.loads((Path(__file__).parent/'fixtures/port-cross-battle-13699633.json').read_bytes())
        self.assertEqual(self.act(),'requested')
        receipt=Continuation.from_log(self.log.getvalue(),('client',1),600)
        outcomes=[]
        for change in history['changes']:
            serial,stamp=change['serial'],change['at']
            fields=deepcopy(self.base['changes'][-1]['fields'])
            if change['in_battle']:
                fields={'battle':True,'ended':False,'own':{'alive':True,'respawn':0}}
            else:
                fields['windowManager']['rows'][0]['windows']['top']=change['top']
            snap=dict(self.base,seq=change['seq'],at=stamp,in_battle=change['in_battle'],battle_serial=serial,
                      changes=[dict(seq=change['seq'],at=stamp,fields=fields)],
                      transitions=[v for v in history['events'] if v['at']<=stamp])
            port=inspect_port(snap,session=0.,now=stamp,build='13699633')
            self.assertEqual(port['phase'],'battle' if change['in_battle'] else 'transition')
            flow=Mock(build='13699633')
            flow.read.return_value=self.state(snap)
            state=dict(session='client',battle_seq=serial,in_battle=change['in_battle'],at=stamp)
            outcomes.append(receipt.poll(state,flow,now=stamp,monotonic=stamp-self.now))
        self.assertEqual(outcomes,['waiting','waiting','waiting','shown_by_both'])

    def test_stale_view_denials_and_sticky_result_cannot_start(self):
        def allowed(s):
            return review_results(self.state(s),serial=1,now=s['at'],build='13699633')
        self.assertFalse(allowed(self.base))
        for component,key,value in [('battleType','status',1),('battleType','denials',{'count':1}),
                ('battleType','selected',False),('continuousBattleEnter','warningReasons',1),
                ('shipSelection','currentShipId',42),('gamefaceGlobalState','gamefaceHasControl',True)]:
            trial=deepcopy(self.first)
            trial['changes'][0]['fields'][component]['rows'][0][key]=value
            self.assertFalse(allowed(trial),component)
        self.assertEqual(self.act(self.first),'view_changed')
        self.assertEqual(self.act(self.base),'view_changed')
        self.clicked.assert_not_called()

    def test_unrelated_label_ambiguity_and_position_change_do_not_click(self):
        for lines in [[('点击继续战斗领取奖励',(1,1))],self.lines+[self.button],[('进入战斗',(1,2))]]:
            self.read.return_value=lines
            self.assertEqual(self.act(),'no_unique_button')
        self.read.side_effect=[self.lines,[('继续战斗！',(1,2))]]
        self.assertEqual(self.act(),'label_changed')
        self.clicked.assert_not_called()
        self.assertEqual(self.log.getvalue(),'')

    def test_stable_solo_geometry_uses_two_snapshots_without_ocr(self):
        point=(1582,1001)
        measure=Mock(return_value=point)
        result=request_again(self.read,Mock(side_effect=[self.first,self.second]),self.clicked,
                             measure=measure,pause=lambda _:None,clock=lambda:self.now,output=self.log)
        self.assertEqual(result,'requested')
        self.assertEqual([call.args[0]['seq'] for call in measure.call_args_list],[323,324])
        self.clicked.assert_called_once_with(point)
        self.read.assert_not_called()
        self.assertIsNotNone(Continuation.from_log(self.log.getvalue(),('client',1),100))

    def exit_view(self):
        # Cycle 19: exit modal at 273, quit at 276, then a normal results
        # window. Reuse the independent results fixture for the last two reads.
        before=deepcopy(self.first)
        before.update(seq=273,in_battle=True,at=self.first['at']-1.5,transitions=[])
        before['changes'][-1].update(seq=273,at=before['at'])
        fields=before['changes'][-1]['fields']
        fields.update(battle=True,ended=False,own=dict(alive=False,respawn=0))
        fields['windowManager']['rows'][0]['windows']['top']='ConfirmExitBattleModalWindow'
        return before

    def test_final_return_skips_requeue_warning_but_never_chooses_next(self):
        live=self.exit_view()
        live['changes'][-1]['fields']['continuousBattleEnter']['rows'][0]['warningReasons']=4
        live['changes'][-1]['fields']['windowManager']['rows'][0]['windows']['top']='Battle'
        clock=[live['at']]
        flow=Mock(build='13699633')
        io=Mock()
        clicks=[]
        def tick(delay):
            clock[0]+=delay
            live.update(at=clock[0],seq=live['seq']+1)
        def open_menu(key):
            self.assertEqual(key,'escape')
            live['changes'][-1]['fields']['windowManager']['rows'][0]['windows']['top']='ConfirmExitBattleModalWindow'
        def click(point,before_press):
            before_press()
            clicks.append(point)
            live.update(self.first,in_battle=False,seq=325,at=clock[0])
        io.key_pulse.side_effect=open_menu
        io.click.side_effect=click
        flow.observe.return_value='port_verified',None
        with patch('tools.queue_asymmetric_port.time.sleep',side_effect=tick), \
             patch('tools.queue_asymmetric_port.time.monotonic',side_effect=lambda:clock[0]):
            receipt=finish_in_port(1,flow,io,Mock(),Mock(),lambda:self.state(deepcopy(live)),
                lambda _:self.lines,Mock(),clock=lambda:clock[0],pause=tick)
        io.key_pulse.assert_called_once()
        self.assertEqual(clicks,[(1100,910)])
        self.assertTrue(receipt['verified_port'])

    def test_sunk_reentry_can_follow_a_long_natural_quit_without_clicking(self):
        # 23_SHARDS and 51_GREECE: the UI remained in the old match for
        # minutes after the first unsuccessful attempt to continue.
        for seconds in (291,357):
            live=self.exit_view()
            born=live['at']
            clock=[born]
            io=Mock()
            flow=Mock(build='13699633')
            flow.observe.return_value='port_verified',None
            def tick(delay):
                clock[0]+=delay
                live.update(at=clock[0],seq=live['seq']+1)
                if clock[0]-born>=seconds:live['in_battle']=False
            def sample():
                return self.state(deepcopy(live))
            with patch('tools.queue_asymmetric_port.time.sleep',side_effect=tick), \
                 patch('tools.queue_asymmetric_port.time.monotonic',side_effect=lambda:clock[0]):
                result=finish_in_port(1,flow,io,Mock(),Mock(),sample,Mock(),Mock(),
                    clock=lambda:clock[0],pause=tick,timeout=75,measure_exit=lambda _:None,passive_sunk_wait=600)
            self.assertEqual(result,dict(verified_port=True,queue_clicks=0,battle_serial=1))
            self.assertGreaterEqual(clock[0]-born,seconds)
            io.key_pulse.assert_not_called()
            io.click.assert_not_called()

    def test_final_spectator_requires_stable_independent_readings_and_never_requeues(self):
        for mode in ('sunk','moved','gone','stale','failed_before_down'):
            with self.subTest(mode=mode):
                live=self.exit_view()
                clock=[live['at']]
                flow=Mock(build='13699633')
                io=Mock()
                clicks=[]
                def tick(delay):
                    clock[0]+=delay
                    if mode!='stale':
                        live.update(at=clock[0],seq=live['seq']+1)
                def click(point,before_press):
                    before_press()
                    clicks.append(point)
                    live.update(self.first,in_battle=False,seq=325,at=clock[0])
                io.click.side_effect=click
                flow.observe.return_value='port_verified',None
                measures=[]
                def measure(snapshot):
                    measures.append(snapshot['seq'])
                    if mode=='moved' and len(measures)%2==0:return 812,543
                    if mode=='gone' or mode=='failed_before_down' and len(measures)>2:return None
                    return 807,543
                def finish():
                    return finish_in_port(1,flow,io,Mock(),Mock(),lambda:self.state(deepcopy(live)),
                        Mock(side_effect=AssertionError('must not click text')),Mock(),clock=lambda:clock[0],
                        pause=tick,timeout=5,measure_exit=measure)
                with patch('tools.queue_asymmetric_port.time.sleep',side_effect=tick), \
                     patch('tools.queue_asymmetric_port.time.monotonic',side_effect=lambda:clock[0]):
                    if mode=='sunk':
                        result=finish()
                        self.assertEqual(result,dict(verified_port=True,queue_clicks=0,battle_serial=1))
                        self.assertGreater(measures[1],measures[0])
                        self.assertEqual(clicks,[(807,543)])
                    else:
                        with self.assertRaises((RuntimeError,TimeoutError)):
                            finish()
                        self.assertEqual(clicks,[])
                io.key_pulse.assert_not_called()

    def test_estuary_final_exit_reobserves_only_known_cursor_misses(self):
        from tests.test_windows_input import Clock, FakeBackend
        from wows_autopilot.task_focus import DutyMenuInput
        from wows_autopilot.windows_input import MenuCursorNotPressed
        for case in ('drift','arrival','persistent','transport','stop','stale'):
            with self.subTest(case=case):
                live=self.exit_view()
                timer=Clock()
                timer.now=live['at']
                backend=FakeBackend()
                flow=Mock(build='13699633')
                flow.observe.return_value='port_verified',None
                measures=[]
                def moves():
                    return [v for v in backend.events if v[0]=='move_absolute']
                def cursor(point):
                    if case=='transport':return True
                    if case!='persistent' and len(moves())>1:return True
                    return case!='arrival' and len(measures)<3
                backend.menu_cursor_matches=cursor
                if case=='transport':backend.fail_event='mouse_down'
                io=DutyMenuInput(backend,Mock(),clock=lambda:timer.now,sleep=timer.sleep)
                def check():
                    if case=='stop' and moves() and len(measures)>=3:raise RuntimeError('manual stop')
                def tick(seconds):
                    timer.sleep(seconds)
                    if case=='stale' and moves():return
                    live.update(at=timer.now,seq=live['seq']+1)
                    if ('mouse_up','left') in backend.events:
                        live.update(self.first,in_battle=False,at=timer.now)
                def point(snapshot):
                    measures.append(snapshot['seq'])
                    return (807,543) if snapshot['seq']<=274 else (818,547)
                def finish():
                    return finish_in_port(1,flow,io,backend,check,lambda:self.state(deepcopy(live)),
                        Mock(),Mock(),measure_exit=point,clock=lambda:timer.now,pause=tick,timeout=9)
                with patch('tools.queue_asymmetric_port.time.sleep',side_effect=tick), \
                     patch('tools.queue_asymmetric_port.time.monotonic',side_effect=lambda:timer.now):
                    if case in ('drift','arrival'):
                        self.assertTrue(finish()['verified_port'])
                        self.assertEqual(moves(),[('move_absolute',807,543),('move_absolute',818,547)])
                        self.assertEqual(backend.events[-2:],[('mouse_down','left'),('mouse_up','left')])
                        self.assertFalse(io.cancel.is_set())
                    elif case=='persistent':
                        with self.assertRaises(MenuCursorNotPressed):finish()
                        self.assertEqual(len(moves()),3)
                    elif case=='stale':
                        with self.assertRaises(TimeoutError):finish()
                        self.assertEqual(len(moves()),1)
                    else:
                        with self.assertRaisesRegex(RuntimeError,'injected transport' if case=='transport' else 'manual stop'):
                            finish()
                        self.assertEqual(len(moves()),1)
                self.assertEqual(backend.events.count(('mouse_down','left')),
                                 int(case in ('drift','arrival','transport')))
                self.assertFalse(any(e[0]=='key_down' for e in backend.events))

    def test_quit_before_spectator_button_appears_rechecks_both_result_observations(self):
        before=self.exit_view()
        self.assertTrue(review_terminal(self.state(before),serial=1,now=before['at'],build='13699633'))
        self.read.return_value=[]
        check=Mock(side_effect=[before,None,self.first,self.second])
        measure=Mock(side_effect=[None,(1582,1001),(1582,1001)])
        result=request_again(self.read,check,self.clicked,follow_quit=True,measure=measure,
                             clock=lambda:self.now,pause=lambda _:None,output=self.log)
        self.assertEqual(result,'requested')
        self.read.assert_called_once_with('results')
        self.assertEqual([call.args[0]['seq'] for call in measure.call_args_list],[273,323,324])
        self.clicked.assert_called_once_with((1582,1001))
        self.assertEqual(len(self.log.getvalue().splitlines()),1)
        continuation=Continuation.from_log(self.log.getvalue(),('client',1),100)
        self.assertIs(continuation.before['in_battle'],False)
        self.assertEqual(continuation.before['seq'],324)

    def test_spectator_geometry_cannot_mix_one_modal_read_and_one_result_read(self):
        exit_view=self.exit_view()
        measure=Mock(side_effect=[(1108,542),(1582,1001),(1582,1001)])
        check=Mock(side_effect=[exit_view,self.first,self.first,self.second])
        result=request_again(self.read,check,self.clicked,follow_quit=True,measure=measure,
                             clock=lambda:self.now,pause=lambda _:None,output=self.log)
        self.assertEqual(result,'requested')
        self.assertEqual([c.args[0]['seq'] for c in measure.call_args_list],[273,323,324])
        self.read.assert_not_called()
        self.clicked.assert_called_once_with((1582,1001))
        self.assertEqual(len(self.log.getvalue().splitlines()),1)

    def test_two_spectator_samples_request_once_without_text_recognition(self):
        before=self.exit_view()
        after=dict(before,seq=274,at=before['at']+.55)
        measure=Mock(return_value=(1108,542))
        result=request_again(self.read,Mock(side_effect=[before,after]),self.clicked,
                             follow_quit=True,measure=measure,pause=lambda _:None,
                             clock=lambda:after['at'],output=self.log)
        self.assertEqual(result,'requested')
        self.clicked.assert_called_once_with((1108,542))
        self.read.assert_not_called()
        self.assertEqual(measure.call_count,2)

    def test_disappearing_modal_pixels_before_quit_wait_for_an_independent_results_pair(self):
        before=self.exit_view()
        fading=dict(before,seq=274,at=before['at']+.55)
        measure=Mock(side_effect=[(1108,542),None,(1582,1001),(1582,1001)])
        checks=Mock(side_effect=[before,fading,None,self.first,self.second])
        self.assertEqual(request_again(self.read,checks,self.clicked,follow_quit=True,
            measure=measure,pause=lambda _:None,clock=lambda:self.now,output=self.log),'requested')
        self.clicked.assert_called_once_with((1582,1001))
        self.assertEqual(len(self.log.getvalue().splitlines()),1)
        self.read.assert_not_called()

    def test_no_quit_handoff_to_other_session_or_battle_or_stale_view(self):
        before=self.exit_view()
        self.read.return_value=[]
        for change in (dict(session=10.),dict(battle_serial=2),dict(seq=273),dict(at=before['at'])):
            check=Mock(side_effect=[before,dict(self.first,**change)])
            self.assertEqual(request_again(self.read,check,self.clicked,follow_quit=True,
                clock=lambda:self.now,pause=lambda _:None,output=self.log),'view_changed')
        self.assertEqual(self.log.getvalue(),'')
        self.clicked.assert_not_called()

    def test_spectator_poll_is_bounded_and_does_not_retry_the_same_scene(self):
        before=self.exit_view()
        self.read.return_value=[]
        check=Mock(return_value=before)
        result=request_again(self.read,check,self.clicked,follow_quit=True,
                             clock=lambda:self.now,pause=lambda _:None,output=self.log)
        self.assertEqual(result,'no_unique_button')
        self.assertEqual(check.call_count,7)
        self.read.assert_called_once()
        self.clicked.assert_not_called()

    def test_quit_gap_and_late_result_animation_never_reuse_a_pre_animation_read(self):
        base=self.first['at']
        now=[base-.70]
        def pause(seconds):now[0]+=seconds
        def check():
            if now[0]<base-.001:return None
            return dict(self.first,at=now[0],seq=323+round((now[0]-base)/.55))
        ready=Mock(side_effect=lambda s: (1582,1001) if s['at']>=base+2.49 else None)
        result=request_again(self.read,check,self.clicked,follow_quit=True,measure=ready,
                             clock=lambda:now[0],pause=pause,output=self.log)
        self.assertEqual(result,'requested')
        self.assertEqual([c.args[0]['seq'] for c in ready.call_args_list][-2:],[328,329])
        self.clicked.assert_called_once_with((1582,1001))
        self.read.assert_not_called()

    def test_unstable_new_result_window_during_animation_cannot_click(self):
        changed=deepcopy(self.second)
        changed['changes'][-1]['seq']+=1
        result=request_again(self.read,Mock(side_effect=[self.first,changed]),self.clicked,
                             follow_quit=True,measure=Mock(return_value=None),
                             clock=lambda:self.now,pause=lambda _:None,output=self.log)
        self.assertEqual(result,'view_changed')
        self.clicked.assert_not_called()
        self.read.assert_not_called()
        self.assertFalse(self.log.getvalue())

    def test_interrupted_spectator_press_never_reopens_the_request(self):
        before=self.exit_view()
        self.clicked.side_effect=RuntimeError('transport')
        check=Mock(side_effect=[before,dict(before,seq=274,at=before['at']+.5),self.first])
        with self.assertRaisesRegex(RuntimeError,'transport'):
            request_again(self.read,check,self.clicked,follow_quit=True,clock=lambda:before['at']+.6,
                          pause=lambda _:None,output=self.log)
        self.assertEqual(check.call_count,2)
        self.clicked.assert_called_once()
        self.assertEqual(len(self.log.getvalue().splitlines()),1)

    def test_geometry_change_never_borrows_an_ocr_confirmation(self):
        result=request_again(self.read,Mock(side_effect=[self.first,self.second]),self.clicked,
                             measure=Mock(side_effect=[(1582,1001),None]),
                             pause=lambda _:None,clock=lambda:self.now,output=self.log)
        self.assertEqual(result,'geometry_changed')
        self.clicked.assert_not_called()
        self.read.assert_not_called()
        self.assertEqual(self.log.getvalue(),'')

    def test_missing_geometry_keeps_both_label_checks(self):
        result=request_again(self.read,Mock(side_effect=[self.first,self.second]),self.clicked,
                             measure=Mock(return_value=None),pause=lambda _:None,
                             clock=lambda:self.now,output=self.log)
        self.assertEqual(result,'requested')
        self.assertEqual(self.read.call_count,2)
        self.clicked.assert_called_once_with(self.button[1])

    def test_attempt_written_before_input_exception(self):
        self.clicked.side_effect=RuntimeError('transport')
        with self.assertRaisesRegex(RuntimeError,'transport'):self.act()
        self.assertIsNotNone(Continuation.from_log(self.log.getvalue(),('client',1),100))

    def test_sunk_and_waiting_for_respawn_have_different_rules(self):
        s=deepcopy(self.first)
        s['in_battle']=True
        row=s['changes'][-1]['fields']
        row.update(battle=True,ended=False,own=dict(alive=False,respawn=0))
        row['windowManager']['rows'][0]['windows']['top']='ConfirmExitBattleModalWindow'
        def check():
            return review_terminal(self.state(s),serial=1,now=self.now,build='13699633')
        self.assertTrue(check())
        row['windowManager']['rows'][0]['windows']['top']='OtherModal'
        self.assertFalse(check())
        row['windowManager']['rows'][0]['windows']['top']='ConfirmExitBattleModalWindow'
        row['own']['respawn']=12
        self.assertFalse(check())
        row['own']['respawn']=0
        row['own']['alive']=True
        self.assertFalse(check())
        row['ended']=True
        self.assertTrue(check())
        row['continuousBattleEnter']['rows'][0]['warningReasons']=4
        self.assertFalse(check())
        row['continuousBattleEnter']['rows'][0]['warningReasons']=0
        row['webBrowserGlobalState']=dict(state='observed',count=1,rows=[dict(browserHasControl=True)])
        self.assertFalse(check())
        row['webBrowserGlobalState']=dict(state='empty',count=0)
        row['surveyData']=dict(state='observed',count=1,rows=[dict(answered=False)])
        self.assertFalse(check())

    def test_spectator_screen_can_only_open_and_modal_can_only_be_reviewed(self):
        s=deepcopy(self.first)
        s['in_battle']=True
        row=s['changes'][-1]['fields']
        row.update(battle=True,ended=False,own=dict(alive=False,respawn=0))
        window=row['windowManager']['rows'][0]['windows']
        def review():
            return tuple(fn(self.state(s),serial=1,now=s['at'],build='13699633')
                         for fn in (review_open_exit,review_terminal))
        window['top']='Battle'
        self.assertEqual(review(),(True,False))
        row['own']['respawn']=10
        self.assertEqual(review(),(False,False))
        row['own']['respawn']=0
        window['top']='ConfirmExitGameModalWindow'
        self.assertEqual(review(),(False,False))
        window['top']='ConfirmExitBattleModalWindow'
        self.assertEqual(review(),(False,True))
        row['continuousBattleEnter']['rows'][0]['warningReasons']=4
        self.assertEqual(review(),(False,False))

    def test_only_one_escape_on_two_consistent_spectator_heartbeats(self):
        press=Mock()
        for after in (None,self.first,dict(self.second,battle_serial=2),dict(self.second,session=77)):
            self.assertFalse(open_spectator_menu(Mock(side_effect=[self.first,after]),press,pause=lambda _:None))
        press.assert_not_called()
        self.assertTrue(open_spectator_menu(Mock(side_effect=[self.first,self.second]),press,pause=lambda _:None))
        press.assert_called_once_with('escape')

    def test_wrong_serial_does_not_downgrade_to_single_source(self):
        c=Continuation.from_log(request_record(self.first,self.now),('client',2),100)
        state=dict(session='client',battle_seq=3,in_battle=True,at=self.now+1)
        self.assertEqual(c.poll(state,None,now=self.now+1,monotonic=3),'origin_unconfirmed')

    def test_replay_shown_without_structured_observer_cannot_count_as_dual_proof(self):
        c=Continuation.from_log(request_record(self.first,self.now),('client',1),100)
        state=dict(session='client',battle_seq=2,in_battle=True,at=self.now+1)
        self.assertEqual(c.poll(state,None,now=self.now+1,monotonic=3),'waiting')
        self.assertEqual(c.poll(state,None,now=self.now+1,monotonic=101),'unconfirmed')

    @unittest.skipUnless(os.name=='nt','Windows daemon')
    def test_completed_match_routes_to_return_only_or_continuation(self):
        from tools import auto_task_daemon as daemon
        flow=Mock(build='13699633')
        flow.read.return_value=self.state(self.first)
        with (tempfile.TemporaryDirectory() as tmp,patch.object(daemon,'game_window',return_value=(22,42)),
              patch.object(daemon,'WORK',Path(tmp)),patch.object(daemon,'STOP',Path(tmp)/'stop'),
              patch.object(daemon.time,'time',return_value=self.now),
              patch.object(daemon.time,'monotonic') as clock,patch.object(daemon.threading,'Thread'),
              patch.object(daemon,'OperatorInput'),patch.object(daemon.PortFlow,'installed',return_value=flow)):
            for limit in (1,2):
                clock.return_value=0
                d=daemon.Daemon()
                d.note=Mock()
                d.launch=Mock()
                d.rebind=Mock(return_value=True)
                d.session='client'
                d.run_seen=d.halt_seen=0
                d.start_task(dict(count=limit),'window')
                d.battle_key=('client',1)
                d.state=Mock(return_value=dict(session='client',battle_seq=1,in_battle=False,guard=False))
                d.outside_intervention=Mock(return_value=None)
                d.child_kind='next_battle'
                d.child=Mock(pid=233)
                d.child.poll.return_value=0
                d.child_log=Path(tmp)/'previous.log'
                d.child_log.write_text('{"completion":"battle_inactive_outcome_unverified"}')
                d.step()
                clock.return_value=4
                d.step()
                if limit==1:
                    d.launch.assert_called_once_with('final_port')
                    self.assertTrue(d.task['return_started'])
                    self.assertEqual(d.task['completed'],limit)
                else:
                    d.launch.assert_called_once_with('results_exit')
