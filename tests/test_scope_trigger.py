"""Scope motion and trigger scheduling on a measured clock, without a client."""
from math import hypot
from unittest import TestCase

from tests import test_main_reload_edge as fixtures
from wows_autopilot.cadenced_aim import CadencedAim
from wows_autopilot.camera_trajectory import CameraTrajectory
from wows_autopilot.sight_drift import TriggerAlignment
from wows_autopilot.main_reload_edge import ReloadEdgeTracker, EDGE_HEADROOM, pair_timing


CTX=('s',1,7)


class BankClockTests(TestCase):
    def observe(self, tracker, t, n, **options):
        pending=options.pop('unconfirmed',())
        _,u,r=fixtures.reading(t,n,**options)
        edge=tracker.observe(u,r,CTX,10,t,unconfirmed=pending)
        weapon={'observed_at':t,'observation_id':u['weapon_observation_id']}
        return edge,tracker.camera_window(weapon,t)

    def test_leading_group_retains_its_own_clock_on_staggered_battery(self):
        tr=ReloadEdgeTracker()
        for n,t in enumerate((100.73,100.81,100.90)):
            edge,_=self.observe(tr,t,n,period=2.6334,when={512:101.14,768:101.14})
        self.assertEqual(edge.ids,(0,256))
        # The unspent bank keeps its own clock but is still 120 ms too early.
        edge,clock=self.observe(tr,101.02,3,period=2.6334,loaded=(0,256),due=101.14,unconfirmed=(0,256))
        self.assertEqual(edge.ids,(512,768))
        self.assertFalse(edge.current(101.02))
        self.assertAlmostEqual(clock[0],.12)
        edge,_=self.observe(tr,101.11,4,period=2.6334,when={0:103.69,256:103.69},due=101.14)
        self.assertEqual(edge.ids,(512,768))
        self.assertTrue(edge.current(101.12))
        self.assertAlmostEqual(edge.due,101.14)

    def test_one_arc_moving_away_keeps_independent_timers(self):
        tr=ReloadEdgeTracker()
        for tick,t in enumerate((100.77,100.84,100.98)):
            edge,_=self.observe(tr,t,tick,off=(0,) if tick==2 else ())
        self.assertEqual(edge.ids,(256,512,768))
        # A gun that has just realigned must not inherit their evidence.
        edge,_=self.observe(tr,100.99,3)
        self.assertIsNone(edge)

    def test_rejoining_turret_keeps_only_its_own_observed_progress(self):
        # Withdrawal #19: three clocks agree. One of the three only
        # re-entered arc for the final two readings before the zero.
        for invalid in (None,'missing_progress','entity','clock','off','one_tick'):
            with self.subTest(invalid=invalid):
                tracker=ReloadEdgeTracker()
                for n,t in enumerate((100.694,100.744,100.793,100.843,100.895,100.945,100.996)):
                    off=(0,768) if n<5 or (invalid=='one_tick' and n==5) or (invalid=='off' and n==6) else (768,)
                    _,u,r=fixtures.reading(t,n,period=2.257,off=off)
                    if n==4:
                        if invalid=='missing_progress':u['guns'][0]['reload_sample']=None
                        if invalid=='entity':u['guns'][0]['ui_entity_id']+=1
                        if invalid=='clock':r['progress_by_gun']['0']['value']-=.01
                    edge=tracker.observe(u,r,CTX,10,t)
                    if n==4:
                        self.assertEqual(edge.ids,(256,512))
                        self.assertIsNone(tracker.other_bank_seconds(CTX,{256,512},t,.2))
                    if n==5 and invalid!='one_tick':self.assertIsNone(edge)
                if invalid is None:
                    self.assertEqual(edge.ids,(0,256,512))
                    self.assertTrue(edge.current(t))
                elif invalid=='off':
                    self.assertEqual(edge.ids,(256,512))
                else:
                    self.assertIsNone(edge)

    def test_slow_split_distinguishes_short_wait_from_fresh_long_reload(self):
        for far in (False,True):
            tr=ReloadEdgeTracker()
            for tick,t in enumerate((100.74,100.82,100.98)):
                edge,_=self.observe(tr,t,tick,period=27.,when={0:127. if far else 101.14})
            if far:self.assertEqual(edge.ids,(256,512,768))
            else:self.assertIsNone(edge)

    def test_no_reuse_of_an_eye_or_an_uncertain_loaded_mount(self):
        tr=ReloadEdgeTracker()
        for n,t in enumerate((100.1,100.2,100.3)):
            edge,clock=self.observe(tr,t,n,period=20.,due=102.3,when={512:102.5,768:102.5})
        self.assertIsNone(edge)  # a slow split battery is only a camera hint
        self.assertAlmostEqual(clock[0],2.)
        wrong={'observed_at':100.3,'observation_id':'foreign'}
        self.assertEqual(tr.camera_window(wrong,100.3),(None,False))
        _,clock=self.observe(tr,100.4,3,loaded=(0,),due=101.)
        self.assertEqual(clock,(None,False))
        _,clock=self.observe(tr,100.5,4,loaded=(0,256,512,768),unconfirmed=(0,256,512,768))
        self.assertEqual(clock,(None,True))
        _,clock=self.observe(tr,100.6,5,loaded=(0,256,512,768),unconfirmed=(0,256,512))
        self.assertEqual(clock,(None,False))

    def test_repeated_observation_token_is_not_a_new_clock(self):
        tr=ReloadEdgeTracker()
        for n,t in enumerate((100.73,100.81,100.93,100.98)):
            _,u,r=fixtures.reading(t,n)
            u['weapon_observation_id']=r['weapon_observation_id']='same'
            self.assertIsNone(tr.observe(u,r,CTX,10,t))
        self.assertIsNone(tr.camera_clock)

    def test_avoid_racing_the_next_projection_without_pushing_the_second_tap_early(self):
        # Withdrawal #4. The next callback changed its calibration request.
        tr=ReloadEdgeTracker()
        for n,t in enumerate((100.8233,100.8801,100.9301)):
            edge,_=self.observe(tr,t,n)
        start=edge.insertion_time(100.9329,[.005],101.47)
        self.assertLess(start+.005,100.9801)
        self.assertTrue(edge.current(start))
        first,last=pair_timing(edge,start)
        self.assertGreaterEqual(first,.01)
        self.assertGreaterEqual(last,.01)
        self.assertGreaterEqual(start+first+last,101.012-1.e-9)

    def test_pair_is_short_on_ready_and_expands_only_for_proven_due_time(self):
        tr=ReloadEdgeTracker()
        for n,t in enumerate((100.78,100.84,100.96)):
            edge,_=self.observe(tr,t,n)
        ready=pair_timing(None,101.)
        self.assertLess(sum(ready),2*fixtures.TAP_SECONDS)
        for advance in range(33):
            at=101.-advance/1000.
            pair=pair_timing(edge,at)
            self.assertTrue(all(.01<=d<=.10 for d in pair))
            self.assertLessEqual(sum(pair),2*fixtures.TAP_SECONDS+1.e-9)
            self.assertGreaterEqual(at+sum(pair),101.012-1.e-9)

    def test_latest_feasible_start_responds_to_measured_input_latency(self):
        tr=ReloadEdgeTracker()
        for n,t in enumerate((100.76,100.85,100.95)):
            e,_=self.observe(tr,t,n)
        fast=e.insertion_time(100.954,[.004,.006],101.8)
        slow=e.insertion_time(100.954,[.011,.014],101.8)
        self.assertLess(slow,fast)
        self.assertTrue(e.current(fast))
        self.assertTrue(e.current(slow))
        self.assertLess(fast+.006,101.)
        self.assertGreater(slow+.011+2*fixtures.TAP_SECONDS,101.)
        self.assertIsNone(e.insertion_time(100.954,[.012],101.))
        self.assertIsNone(e.insertion_time(100.8,[.012],101.8))


class StagedSalvoTests(TestCase):
    def stage(self,err=0.,hold=False):
        f=fixtures.TimedInputTests()
        f.setUp()
        f.actor.poll_reload_edge=True
        for i,t in enumerate((100.72,100.83,100.947),1):
            f.feed(t,i,continuous=True,err=err,hold=hold)
        self.assertIsNone(f.actor.candidate)
        self.assertIsNone(f.actor.pending)
        self.assertFalse(f.reserved)
        return f

    def test_post_shot_cadence_used_only_for_the_next_nearby_bank(self):
        # Pass an actual recorded-shaped shot through commit and the
        # next observation. A shot's target is separate from its context.
        def advance(lag,*,loaded=False,target=7):
            f=fixtures.TimedInputTests()
            f.setUp()
            actor=f.actor
            actor.poll_reload_edge=True
            when={i:101.+lag for i in (256,512,768)}
            for tick,t in enumerate((100.70,100.755,100.815,100.87,100.925,100.982),1):
                f.feed(t,tick,period=2.257,when=when,continuous=True)
            f.clock.now=100.989
            self.assertTrue(actor.poll_trigger(CTX,6,f.clock.now))
            shot=f.fire()
            self.assertEqual(shot['timed_gun_ids'],[0])
            f.feed(101.154 if loaded else 101.105,7,err=5,period=2.257,continuous=True,
                   target=target,loaded=(0,256,512,768) if loaded else (0,),when=when)
            action=next(e['cadence'] for e in reversed(actor.events) if e['kind']=='aim')
            self.assertEqual(action['state'],'new_preaim_trajectory')
            self.assertIsNone(actor.candidate)
            self.assertEqual(len(f.reserved),1)
            return action
        normal=advance(1.)
        self.assertGreater(normal['duration_seconds'],.045)
        self.assertEqual(advance(.142,target=8)['duration_seconds'],normal['duration_seconds'])
        for action in (advance(.142),advance(.142,loaded=True)):
            self.assertEqual(action['base_displacement_counts'],normal['base_displacement_counts'])
            self.assertLess(action['duration_seconds'],.024)

    def test_high_rate_poll_without_another_weapon_callback_brackets_zero(self):
        f=self.stage()
        f.clock.now=100.96
        self.assertFalse(f.actor.poll_trigger(CTX,3,f.clock.now))
        self.assertFalse(f.reserved)
        f.clock.now=100.990
        self.assertTrue(f.actor.poll_trigger(CTX,3,f.clock.now))
        shot=f.fire()
        self.assertTrue(shot['input_sequence_complete'])
        self.assertIn('planned_dispatch_at',shot['timed_salvo'])
        first,last=[z['checked_game_clock'] for z in shot['input_press_checks']]
        self.assertLess(first,101.)
        self.assertGreater(last,101.)
        self.assertLess(last-first,2*fixtures.TAP_SECONDS)
        self.assertAlmostEqual(last-first,shot['timed_salvo']['interval_seconds'])
        self.assertEqual(shot['timed_salvo']['ready_observed'],False)
        self.assertFalse(shot['reload_transition_verified'])
        self.assertEqual(len(f.reserved),1)
        self.assertFalse(f.actor.poll_trigger(CTX,3,f.clock.now))
        self.assertFalse(f.io.held)

    def test_short_stroke_and_release_follow_the_same_leading_clock(self):
        f=fixtures.TimedInputTests()
        f.setUp()
        a=f.actor
        a.poll_reload_edge=True
        # Already inside the ordinary tolerance but heading towards
        # the edge. No click is possible yet. Only one review still fits.
        for n,t in enumerate((100.745,100.800,100.855,100.910),1):
            f.feed(t,n,err=2.7,continuous=True,period=2.63)
        self.assertTrue(a.moving)
        event=next(x for x in reversed(a.events) if x['kind']=='aim')
        motion=event['cadence']
        self.assertTrue(motion['terminal_centring'])
        self.assertAlmostEqual(motion['zero_in_s'],.090)
        self.assertLess(motion['press_in_s'],motion['zero_in_s'])
        self.assertFalse(a.candidate or a._staged)
        for i in range(10):
            f.clock.now=100.910+.005*i
            a.tick(f.io)
        self.assertFalse(f.reserved)
        self.assertFalse(a.moving)
        # A post-motion packet is still mandatory. A prediction alone
        # must never be able to release an aimed bank.
        f.clock.now=100.964
        self.assertFalse(a.poll_trigger(CTX,4,f.clock.now))
        f.feed(100.967,5,continuous=True,err=.25,period=2.63)
        self.assertIsNotNone(a._staged)
        f.clock.now=100.992
        self.assertTrue(a.poll_trigger(CTX,5,f.clock.now))
        shot=f.fire()
        self.assertLess(shot['input_game_clock'],101.)
        self.assertGreater(shot['last_input_game_clock'],101.)
        self.assertEqual(shot['requested_clicks'],2)
        self.assertAlmostEqual(shot['check']['aim_error_ui_pixels'],.25)

    def test_ready_shot_does_not_move_for_optional_centring(self):
        f=fixtures.TimedInputTests()
        f.setUp()
        f.actor.poll_reload_edge=True
        f.feed(100.8,1,continuous=True,err=2.9,loaded=(0,),off=(256,512,768))
        self.assertFalse(f.actor.moving)
        self.assertIsNotNone(f.actor.candidate)
        self.assertTrue(f.fire()['input_sequence_complete'])

    def test_fresh_read_overrides_and_does_not_freeze_the_earlier_point(self):
        f=self.stage()
        self.assertIsNotNone(f.actor._staged)
        f.feed(101.002,4,continuous=True,loaded=(0,256,512,768))
        self.assertIsNone(f.actor._staged)
        self.assertIsNone(f.actor.candidate['reload_edge'])
        self.assertEqual(f.actor.pending['lead']['observed_at'],101.002)
        self.assertTrue(f.fire()['input_sequence_complete'])
        self.assertEqual(len(f.reserved),1)

    def test_fresh_same_bank_read_at_dispatch_does_not_restart_a_later_timer(self):
        # Arno pursuit #16. The last two good readings share a full frame.
        # The next full frame arrived 9.6 ms before zero, before the later
        # timer. The earlier usable slot still had both current aim rays.
        for case in ('same','next_frame','helm','moved','blocked','skipped','changed_group','hold'):
            with self.subTest(case=case):
                f=fixtures.TimedInputTests()
                f.setUp()
                a=f.actor
                a.poll_reload_edge=True
                for i,t in enumerate((100.804,100.868,100.928),1):
                    f.feed(t,i,continuous=True,full_frame=47,period=2.257,err=1.7)
                self.assertIsNotNone(a._staged)
                self.assertLessEqual(a._staged[0],100.981)
                self.assertFalse(a.poll_trigger(CTX,47,100.981,superseded=True))
                if case=='helm':a.on_navigation_input()
                if case=='blocked':a.core.clear=False
                f.feed(100.981,5 if case=='skipped' else 4,full_frame=48 if case=='next_frame' else 47,
                       continuous=True,period=2.257,err=7. if case=='moved' else 2.7,
                       off=(768,) if case=='changed_group' else (),hold=case=='hold')
                if case=='same':
                    self.assertIsNone(a._staged)
                    self.assertIsNotNone(a.candidate)
                    self.assertEqual(a.candidate['lead']['observed_at'],100.981)
                    self.assertEqual(a.candidate['check']['aim_error_ui_pixels'],2.7)
                    result=f.fire()
                    self.assertLess(result['input_game_clock'],101.)
                    self.assertGreater(result['last_input_game_clock'],101.)
                    self.assertEqual(len(f.reserved),1)
                else:
                    self.assertIsNone(a.candidate)
                    self.assertFalse(f.reserved)

    def test_early_packet_never_turns_into_unconditional_input(self):
        for reason in ('context','frame','reply','helm','blocker','gap','stop','ui','poorer_ray',
                       'hold','clock','headroom','policy','time_rollback'):
            with self.subTest(reason=reason):
                f=self.stage(5. if reason=='poorer_ray' else 0.,reason=='hold')
                a=f.actor
                if reason=='helm':a.on_navigation_input()
                if reason=='blocker':a.set_release_blocker('slot','torpedo')
                if reason=='gap':a.pause_for_order_refresh()
                if reason=='stop':a.stop()
                if reason=='ui':f.feed(100.966,4,err=17.,continuous=True)
                if reason=='policy':a.fire_policy_report['revision']+=1
                f.clock.now={'clock':101.06,'headroom':101.010,'time_rollback':100.90}.get(reason,100.992)
                if reason=='headroom':
                    self.assertTrue(a._edge.current(f.clock.now))
                    self.assertGreater(f.clock.now+.01+EDGE_HEADROOM-100.947,.15)
                key=('s',1,8) if reason=='context' else CTX
                self.assertFalse(a.poll_trigger(key,4 if reason=='frame' else 3,f.clock.now,
                                                superseded=reason=='reply'))
                self.assertFalse(a.poll_trigger(CTX,3,100.995))
                self.assertFalse(f.reserved)
                self.assertFalse(f.io.backend.events)

    def test_fresh_helm_projection_does_not_renew_the_camera_settle_timer(self):
        # Pursuit 9 #14. No camera motion in 88 ms, helm completed 4 ms ago.
        for age,expected in ((.088,True),(.024,False)):
            with self.subTest(camera_age=age):
                f=self.stage()
                a=f.actor
                a.last_input=101.001-age
                f.clock.now=100.997
                a.on_navigation_input()
                self.assertIsNone(a._staged)
                self.assertIsNone(a.candidate)
                f.feed(101.001,4,loaded=(0,),off=(512,768),continuous=True,
                       when={256:101.141},period=2.63)
                self.assertEqual(bool(a.candidate),expected)
                if expected:
                    self.assertEqual(a.candidate['aimed_ready_guns'],[0])
                    self.assertTrue(f.fire()['input_sequence_complete'])
                else:
                    self.assertFalse(f.reserved)

    def test_pending_gun_is_not_retriggered_by_another_early_timer(self):
        tr=ReloadEdgeTracker()
        for n,t in enumerate((100.71,100.84,100.97)):
            _,u,r=fixtures.reading(t,n,period=2.63,loaded=(0,),off=(512,768))
            early=tr.observe(u,r,CTX,10,t,unconfirmed=(0,))
        self.assertEqual(early.ids,(256,))
        self.assertTrue(early.current(100.97))
        self.assertNotIn(0,early.ids)
        self.assertAlmostEqual(tr.camera_clock[2],101.)
        _,u,r=fixtures.reading(101.002,4,loaded=(0,256),off=(512,768))
        self.assertIsNone(tr.observe(u,r,CTX,10,101.002,unconfirmed=(0,)))

    def first_bank(self):
        f=fixtures.TimedInputTests()
        f.setUp()
        f.actor.poll_reload_edge=True
        for tick,t in enumerate((100.70,100.755,100.815,100.87,100.925,100.982),1):
            f.feed(t,tick,period=2.257,when={256:101.142,512:101.142,768:101.142},continuous=True)
        f.clock.now=100.989
        self.assertTrue(f.actor.poll_trigger(CTX,6,f.clock.now))
        first=f.fire()
        self.assertEqual(first['timed_gun_ids'],[0])
        self.assertEqual(f.actor.pending_gun_ids,{0})
        return f,first

    def test_next_group_brackets_its_clock_before_first_ack_even_if_aim_changes(self):
        for gun_left_arc in (False,True):
            with self.subTest(turned=gun_left_arc):
                f,first=self.first_bank()
                a=f.actor
                f.feed(101.103,7,period=2.257,loaded=(0,),due=101.142,continuous=True,
                       off=(0,) if gun_left_arc else ())
                self.assertEqual(a._edge.ids,(256,512,768))
                self.assertIsNotNone(a._staged)
                self.assertFalse(a.moving)
                f.clock.now=101.141
                self.assertTrue(a.poll_trigger(CTX,7,f.clock.now))
                second=f.fire()
                self.assertEqual(second['timed_gun_ids'],[256,512,768])
                self.assertEqual(second['other_pending_gun_ids'],[0])
                self.assertLess(second['input_game_clock'],101.142)
                self.assertGreater(second['last_input_game_clock'],101.142)
                self.assertFalse(first['reload_transition_verified'])
                self.assertFalse(second['reload_transition_verified'])
                self.assertEqual(len(f.reserved),2)
                self.assertFalse(f.io.held)
                # Later bank acknowledges first. A READY on the earlier
                # mount still cannot qualify as a third trigger.
                f.feed(101.27,8,period=2.257,due=103.46,loaded=(0,),continuous=True)
                self.assertEqual(second['reload_guns_observed'],[256,512,768])
                self.assertFalse(first['reload_transition_verified'])
                self.assertEqual(a.pending_gun_ids,{0})
                self.assertFalse(a.candidate or a._staged)
                f.feed(101.37,9,period=2.257,due=103.46,when={0:103.55},continuous=True)
                self.assertEqual(first['reload_guns_observed'],[0])
                self.assertFalse(a._fire_observation_pending)

    def test_pending_release_and_arrived_release_produce_same_next_deadline(self):
        for period in (2.257,27.):
            clocks=[]
            for mode in ('early','late'):
                f=fixtures.TimedInputTests()
                f.setUp()
                f.actor.poll_reload_edge=True
                for tick,t in enumerate((100.70,100.78,100.85,100.91),1):
                    f.feed(t,tick,period=period,loaded=(0,),due=101.04,continuous=True,allowed=False)
                f.feed(100.92,5,period=period,loaded=(0,),due=101.04,continuous=True)
                first=f.fire()
                self.assertEqual(first['aimed_ready_guns_before'],[0])
                kwargs={'loaded':(0,)} if mode=='late' else {'when':{0:100.97+period}}
                f.feed(101.001,6,period=period,due=101.04,continuous=True,**kwargs)
                self.assertIsNotNone(f.actor._staged)
                clocks.append((f.actor._staged[0],f.actor._edge.ids))
            self.assertEqual(clocks[0],clocks[1])

    def test_next_three_banks_can_fire_before_an_ack_and_never_repeat_the_first(self):
        f=fixtures.TimedInputTests()
        f.setUp()
        actor=f.actor
        actor.poll_reload_edge=True
        zeros={i*256:101.+.10*i for i in range(4)}
        for tick,t in enumerate((100.73,100.81,100.88),1):
            f.feed(t,tick,period=2.257,when=zeros,continuous=True)
        for index,(gun,due) in enumerate(zeros.items()):
            outstanding=tuple(g for g in zeros if g<gun)
            f.feed(due-.039,index+4,period=2.257,loaded=outstanding,when=zeros,continuous=True)
            self.assertEqual(actor._edge.ids,(gun,))
            f.clock.now=actor._staged[0]
            self.assertTrue(actor.poll_trigger(CTX,index+4,f.clock.now))
            shot=f.fire()
            self.assertEqual(shot['timed_gun_ids'],[gun])
            self.assertEqual(shot.get('other_pending_gun_ids',[]),list(outstanding))
            self.assertLessEqual(shot['input_game_clock'],due+.00001)
            self.assertGreater(shot['last_input_game_clock'],due)
        self.assertEqual(len(f.reserved),4)
        self.assertFalse(f.io.held)

    def test_followup_preserves_only_an_already_locked_view_with_a_proven_spare(self):
        from wows_autopilot.combat_runtime import CombatRuntime
        from wows_autopilot.moving_aim_request import ProjectionExchange
        for case in ('ready_soon','outside','different_target','cold','out_of_arc','no_lock','wide'):
            with self.subTest(case=case):
                f=fixtures.TimedInputTests()
                f.setUp()
                f.actor.poll_reload_edge=True
                due=105. if case=='outside' else 101.142
                off=(256,512,768) if case=='out_of_arc' else ()
                for tick,t in enumerate((100.73,100.82,100.90,101.),1):
                    if case=='cold' and tick<4:continue
                    f.feed(t,tick,period=27.,loaded=(0,),due=due,off=off,continuous=True,allowed=tick==4)
                self.assertEqual(f.fire()['aimed_ready_guns_before'],[0])
                _,ui,reload=fixtures.reading(101.,4,period=27.,loaded=(0,),due=due,off=off)
                rt=CombatRuntime.__new__(CombatRuntime)
                rt.actor=f.actor
                rt.controller=fixtures.NS(weapons=fixtures.NS(ui_schema=None))
                rt.world=f.world
                rt._reload_ui=ui
                rt._reload_observation=reload
                rt.reload_view=fixtures.ReloadViewCycle(27.)
                rt.mode='aim' if case!='wide' else 'wide_reload'
                rt.observation_subject=CTX
                rt.exchange=ProjectionExchange('cap')
                rt.events=[]
                rt.decision={'focus_id':8 if case=='different_target' else 7}
                rt.lock=fixtures.NS(semantics_verified=case!='no_lock',target_id=7,source_frame=4,context='s/1')
                rt._observe_main_feedback(False,f.clock.now)
                self.assertEqual(rt.reload_status['wide_reload'],case!='ready_soon')
                self.assertFalse(rt.reload_status['weapon_release_authorized'])
                if case=='ready_soon':
                    self.assertEqual(rt.observation_subject,CTX)
                    self.assertEqual(rt.reload_status['reason'],'other_aligned_fast_bank')
                    self.assertAlmostEqual(rt.reload_status['remaining_seconds'],due-f.clock.now)
                    self.assertIsNone(f.actor.other_bank_seconds(CTX,101.25,3.))
                self.assertFalse(f.actor.candidate or f.actor._staged)
                self.assertEqual(len(f.reserved),1)

    def test_receipt_for_spent_slow_gun_preserves_the_next_two_groups(self):
        # A has fired. B is about to load and C is 360 ms behind B.
        # An early or late receipt for A must leave the same B+C plan.
        for spent,delay,expected_wait in ((True,.36,True),(True,3.,False),(False,.36,False)):
            for early in ((True,False) if spent else (True,)):
                with self.subTest(spent=spent,delay=delay,early=early):
                    f=fixtures.TimedInputTests()
                    f.setUp()
                    actor=f.actor
                    when={0:127.89,256:101.,512:101.+delay,768:101.+delay}
                    if spent:
                        f.feed(100.82,1,period=27.,loaded=(0,),due=101.,continuous=True)
                        self.assertEqual(f.fire()['aimed_ready_guns_before'],[0])
                    for tick,t in enumerate((100.90,100.94,100.98,101.02),2):
                        loaded=[] if early else [0]
                        if t>101.:loaded.append(256)
                        _,ui,reload=fixtures.reading(t,tick,period=27.,loaded=loaded,when=when)
                        reload.update(state='decoded_reload_observation',unit_semantics_verified=True,
                            remaining_seconds_by_gun={key:q['max']-q['value']
                                for key,q in reload['progress_by_gun'].items()})
                        world=fixtures.NS(source_session='s',battle_serial=1,sequence=tick,
                                          game_clock=t,own_id=10)
                        report=actor.refresh_fire_policy(fixtures.proposal(tick,t),world,ui,t,
                                target_id=7,order_expires_at=t+.7,reload_observation=reload)
                        if tick==4:
                            self.assertEqual(report.get('due_gun_ids'),None if expected_wait else [256])
                    self.assertEqual(report['may_prepare_final'],not expected_wait)
                    self.assertEqual(report['reason']=='bounded_wait_for_combined_salvo',expected_wait)
                    if expected_wait:self.assertAlmostEqual(report['verified_missing_reload_seconds'],.34)

    def test_shared_gesture_rejects_pre_input_samples_and_overlapping_mount_claims(self):
        f,_=self.first_bank()
        a=f.actor
        f.feed(101.01,7,period=2.257,loaded=(0,),due=101.142,continuous=True)
        self.assertFalse(a._staged or a.candidate)
        self.assertIn('awaiting_post_press_observation',a.waiting_reason)
        f.feed(101.103,8,period=2.257,loaded=(0,),due=101.142,continuous=True)
        f.clock.now=101.141
        self.assertTrue(a.poll_trigger(CTX,8,f.clock.now))
        a._fire_observation_pending[1]['gun_ids'].add(256)
        with self.assertRaisesRegex(ValueError,'previous reload'):
            f.fire()
        self.assertEqual(len(f.reserved),1)
        self.assertFalse(f.io.held)

    def test_first_checked_tap_can_still_be_cancelled_at_the_transport(self):
        f=self.stage()
        f.clock.now=100.989
        self.assertTrue(f.actor.poll_trigger(CTX,3,f.clock.now))
        def reserve(shot):
            f.reserved.append(shot)
            f.actor.on_navigation_input()
        result=f.actor.commit(f.io,reserve,fire_mode='salvo')
        self.assertFalse(result['input_inserted'])
        self.assertIn('navigation',result['input_deferral_reason'])
        self.assertFalse(f.io.held)
        self.assertEqual(len(f.reserved),1)


class CameraOpportunityTests(TestCase):
    def test_clocked_point_uses_both_rays_without_extending_the_deadline(self):
        error=(1.,.2)
        p=TriggerAlignment(.098,.090,error,(.6,.1))
        point,last=p.placement(error,(2.3,.2),(22.,0.),.056,.004,.03,3.2)
        self.assertTrue(last)
        self.assertGreater(point[0],2.)
        self.assertLess(point[0],3.2)
        self.assertAlmostEqual(point[1],.15)
        self.assertEqual(error,(1.,.2))
        early=TriggerAlignment(.045,.039,error,(.6,.1))
        _,last=early.placement(error,error,None,.056,.004,.03,3.2)
        self.assertFalse(last)

    def test_small_changes_during_reload_do_not_move_the_camera(self):
        camera=CadencedAim(tolerance_pixels=3.2)
        camera.observe('enemy',0,(0.,0.),0.,0.)
        for i in range(1,20):
            t=i*.055
            action=camera.observe('enemy',i,((-1)**i*6.,.4),t,t+.004,
                fast_review=True,tracking=True,sight_rate=(60.,0.),reload_remaining=2.63-t)
            self.assertEqual(action['state'],'native_reload_tracking')
            self.assertFalse(camera.step(t+.03))
        self.assertFalse(camera.decision_times)
        action=camera.observe('enemy',20,(6.,.4),1.1,1.104,fast_review=True,
                              tracking=True,reload_remaining=.20)
        self.assertEqual(action['state'],'new_preaim_trajectory')
        self.assertTrue(camera.step(1.104))
        self.assertEqual(camera.tolerance,3.2)

    def test_acquisition_large_drift_and_changed_clocks_remain_responsive(self):
        for e,left in ((42.,2.3),(6.,None),(6.,0.),(6.,.10)):
            camera=CadencedAim(tolerance_pixels=3.2)
            camera.observe('enemy',0,(0.,0.),0.,0.)
            action=camera.observe('enemy',1,(e,0.),.05,.054,fast_review=True,
                                  tracking=True,reload_remaining=left)
            self.assertEqual(action['state'],'new_preaim_trajectory')
        camera=CadencedAim(tolerance_pixels=3.2)
        action=camera.observe('enemy',1,(6.,0.),0.,.004,fast_review=True,
                              tracking=True,reload_remaining=2.5)
        self.assertEqual(action['state'],'new_preaim_trajectory')

    def test_firing_resets_the_aim_but_not_the_same_sensor_cadence(self):
        # Moving single-barrel trial, frame 48. The next aimed bank
        # becomes ready during the first new placement after a double tap.
        stream=(CTX,'capture',10,501,888,1,(1.,1.),(768,433))
        def trial(*,retain=True,sensor=stream,gap=.101,due=.039):
            cam=CadencedAim(tolerance_pixels=3.2)
            cam.reference_scale=cam.trajectory.scale=(1.,1.)
            for i,t in enumerate((.000,.052,.110,.168,.275,.384,.442,.499)):
                cam.observe((CTX,'preaim'),i,(0.,0.),t,t+.005,
                            fast_review=True,tracking=True,feedback_stream=stream)
            cam.halt(keep_feedback=retain)
            self.assertIsNone(cam.key)
            self.assertIsNone(cam.stroke)
            self.assertEqual(cam.state,'idle')
            cam.observe((CTX,'final'),8,(0.,0.),.556,.561,fast_review=True,
                        tracking=True,ready_final=True,feedback_stream=stream)
            cam.halt(keep_feedback=True)
            t=.556+gap
            action=cam.observe((CTX,'preaim'),9,(-3.47,.88),t,t+.0054,
                               fast_review=True,tracking=True,feedback_stream=sensor,followup_in=due)
            self.assertEqual(action['state'],'new_preaim_trajectory')
            return cam,action,t
        cold=trial(retain=False)[1]
        cam,action,t=trial()
        self.assertEqual(action['base_displacement_counts'],cold['base_displacement_counts'])
        self.assertLess(action['duration_seconds'],.024)
        self.assertGreater(cold['duration_seconds'],.045)
        self.assertEqual(trial(due=0.)[1]['duration_seconds'],action['duration_seconds'])
        for options in (dict(due=None),dict(due=2.584),dict(gap=.26),dict(sensor=None),
                        dict(sensor=stream[:-1]+((768,500),)),
                        dict(sensor=(('s',1,8),)+stream[1:])):
            self.assertEqual(trial(**options)[1]['duration_seconds'],cold['duration_seconds'])
        end=[0,0]
        for i in range(10):
            now=t+.0054+i*.005
            move=cam.step(now)
            if move:
                cam.committed(move,now)
                last=now
                end=[a+b for a,b in zip(end,move)]
        self.assertEqual(end,[-3,1])
        self.assertGreaterEqual(t+.05055-last,.030)

    def test_feedback_stroke_keeps_integer_endpoint_limits_and_actual_timestamps(self):
        for hz in (60,100,120,240,1000):
            for goal in ((-3.,.3),(5.,-1.),(9.,4.),(16.,4.),(81.,-18.)):
                cam=CameraTrajectory.main_view(pixels_per_count=(1.,1.))
                cam.main_timing(calibrated_close=False,tracking=True)
                cam.observe('x',1,goal,5.,5.006,calibrate=False)
                nominal=cam.duration
                cam.fit_feedback(.053,.006,.030)
                if hypot(*goal)>12.:
                    self.assertEqual(cam.duration,nominal)
                    self.assertEqual(cam.sample_lead,0.)
                last=None
                for tick in range(hz):
                    now=5.006+tick/hz
                    move=cam.step(now)
                    if move:
                        if last is not None:self.assertGreaterEqual(now-last,1/120.-1.e-10)
                        last=now
                        cam.committed(move,now)
                        self.assertEqual(cam.history[-1][0],now)
                        self.assertLessEqual(max(abs(m) for m in move),80)
                    if cam.finished(now):break
                self.assertEqual(cam.sent,list(map(round,goal)))
