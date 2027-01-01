from types import SimpleNamespace as NS
import unittest
from wows_autopilot.reload_view_cycle import ReloadViewCycle


class ReloadViewCycleTests(unittest.TestCase):
    def world(self,t,seq=1,battle=1):
        return NS(source_session='s',battle_serial=battle,own_id=10,sequence=seq,game_clock=t)
    def ui(self,w,states=('RELOAD','RELOAD')):
        return {'state':'decoded_ui_observation','context':'s/'+str(w.battle_serial),'source_frame':w.sequence,
            'guns':[{'ui_gun_id':i,'state_name':s} for i,s in enumerate(states)],
            'ui_ready_and_aimed_gun_ids':[i for i,s in enumerate(states) if s=='READY'],
            'ready_ui_gun_ids':[i for i,s in enumerate(states) if s=='READY']}
    def shot(self,t=100.,n=1,inserted=True):
        return {'context':('s',1),'number':n,'input_game_clock':t,'input_inserted':inserted,'aimed_ready_guns_before':[0,1]}
    def start(self):
        c=ReloadViewCycle(27.,5.,duration_source='fixture artillery shotDelay')
        c.observe_shots([self.shot()],self.world(100.),100.)
        w=self.world(100.5,2);c.observe(w,self.ui(w),100.5)
        return c
    def countdown(self,w,values,**changes):
        r={'state':'decoded_reload_observation','context':['s',1],'own_id':10,'source_frame':w.sequence,
            'observed_at':w.game_clock,'remaining_seconds_by_gun':values,'unit_semantics_verified':True}
        r.update(changes);return r

    def test_delayed_timed_receipt_cannot_rewind_later_shot(self):
        cycle=ReloadViewCycle(2.6334)
        first=dict(self.shot(100.,11),timed_salvo={'expected_at':100.02},
                   timed_gun_ids=[512],reload_transition_verified=False)
        second=dict(self.shot(100.152,12),aimed_ready_guns_before=[768])
        cycle.observe_shots([first,second],self.world(100.34),100.34)
        self.assertEqual(cycle.status()['shot_number'],12)
        first['reload_transition_verified']=True
        cycle.observe_shots([first,second],self.world(100.42,2),100.42)
        self.assertEqual(cycle.status()['shot_number'],12)
        self.assertEqual(cycle.cycle['guns'],{768})
        self.assertEqual(len(cycle.drain_events()),1)

    def test_late_bank_cannot_own_view_while_more_recent_bank_awaits_feedback(self):
        cycle=ReloadViewCycle(27.)
        one=dict(self.shot(100.,1),timed_salvo={'expected_at':100.01},
                 timed_gun_ids=[0],reload_transition_verified=False)
        two=dict(self.shot(100.2,2),timed_salvo={'expected_at':100.21},
                 timed_gun_ids=[1],reload_transition_verified=False)
        cycle.observe_shots([one],self.world(100.1),100.1)
        one['reload_transition_verified']=True
        cycle.observe_shots([one,two],self.world(100.3,2),100.3)
        self.assertIsNone(cycle.cycle)
        two['reload_transition_verified']=True
        cycle.observe_shots([one,two],self.world(100.6,3),100.6)
        self.assertEqual(cycle.cycle['guns'],{1})
        self.assertEqual(len(cycle.drain_events()),1)

    def test_a_spare_keeps_the_view_before_the_first_reload_ack(self):
        cycle=ReloadViewCycle(27.)
        shot=dict(self.shot(),fire_mode='salvo',aimed_ready_guns_before=[0])
        cycle.observe_shots([shot],self.world(100.),100.)
        w=self.world(100.15,2)
        ui=self.ui(w,('READY','READY'))
        view=cycle.observe(w,ui,w.game_clock,ready_reopen_allowed=True)
        self.assertFalse(view['wide_reload'])
        self.assertEqual(view['reason'],'available_unfired_guns')
        self.assertIsNone(cycle.cycle['busy_at'])
        self.assertFalse(view['weapon_release_authorized'])

    def test_unspent_aligned_timer_survives_the_other_wings_stale_period(self):
        for aligned,valid in ((True,True),(False,False)):
            cycle=ReloadViewCycle(3.5)
            for n in range(4):
                w=self.world(100.+n*.5,n)
                ui=self.ui(w,('RELOAD','READY'))
                ui['guns'][0].update(ui_entity_id=76,reload_sample={'max':2.6334,'value':.027+.5*n},
                                     aim_ready_from_ui=aligned,invalid=False,unreachable=False)
                cycle.observe(w,ui,w.game_clock)
            cycle.observe_shots([dict(self.shot(101.524),aimed_ready_guns_before=[1])],w,101.67)
            out=cycle.observe(w,ui,101.67)
            self.assertEqual(out['wide_reload'],not valid)
            self.assertFalse(out['weapon_release_authorized'])
            if valid:
                self.assertEqual(out['remaining_source'],'other_aligned_progress')
                self.assertAlmostEqual(out['remaining_seconds'],2.6334-1.527-.17)

    def test_same_gun_dynamic_period_preserves_scope_on_fast_reload(self):
        cycle=ReloadViewCycle(3.5)
        for n,(period,value) in enumerate(((2.926,.33),(2.926,.83),(2.926,1.34),(2.6334,1.70))):
            w=self.world(100.+n*.5,n)
            ui=self.ui(w,('RELOAD',))
            ui['guns'][0].update(ui_entity_id=72,reload_sample={'max':period,'value':value})
            cycle.observe(w,ui,w.game_clock)
        cycle.observe_shots([dict(self.shot(102.),aimed_ready_guns_before=[0])],w,102.)
        out=cycle.observe(w,ui,102.)
        self.assertAlmostEqual(out['remaining_seconds'],2.6334)
        self.assertFalse(out['wide_reload'])
        self.assertFalse(out['weapon_release_authorized'])
        cycle.bind(self.world(1.,1,2))
        self.assertIsNone(cycle._observed_period([0],1.))

    def test_short_spawn_estimate_never_closes_and_reopens_between_camera_reads(self):
        for keep,period,expected in ((True,3.10156,False),(False,3.10156,True),(True,3.6,True)):
            with self.subTest(keep=keep,period=period):
                cycle=ReloadViewCycle(3.)
                for i in range(4):
                    w=self.world(170.897+.5*i,i+1)
                    ui=self.ui(w)
                    for gun in ui['guns']:
                        gun.update(ui_entity_id=40+gun['ui_gun_id'],
                                   reload_sample={'max':period,'value':.2+.5*i})
                    cycle.observe(w,ui,w.game_clock)
                cycle.observe_shots([self.shot(172.663)],w,172.721)
                status=cycle.observe(w,ui,172.727,maintaining_scope=keep)
                self.assertEqual(status['wide_reload'],expected)
                self.assertFalse(status['weapon_release_authorized'])
                self.assertTrue(cycle.status()['wide_reload'])
                if keep and not expected:
                    self.assertEqual(status['reason'],'retain_scope_until_next_camera_read')
                # A measured countdown from a new frame overrides the estimate.
                w=self.world(172.90,5)
                now=cycle.observe(w,self.ui(w),172.90,maintaining_scope=keep,
                    reload_observation=self.countdown(w,{0:7.,1:7.}))
                self.assertTrue(now['wide_reload'])

    def test_measured_round_trip_only_retains_a_locked_fast_battery(self):
        for period,locked,cost,wide in ((3.96,True,1.043,False),(4.4,True,.8,False),
                                       (3.96,False,1.,True),(3.96,True,None,True),
                                       (3.96,True,.18,True),(6.5,True,8.,True)):
            with self.subTest(period=period,locked=locked,cost=cost):
                cycle=ReloadViewCycle(period)
                cycle.observe_shots([self.shot()],self.world(100.),100.)
                w=self.world(100.2,2)
                state=cycle.observe(w,self.ui(w),100.2,maintaining_scope=locked,return_cost=cost)
                self.assertIs(state['wide_reload'],wide)
                self.assertEqual(state['preaim_seconds'],3.)
                self.assertFalse(state['weapon_release_authorized'])
                self.assertTrue(cycle.status()['wide_reload'])
                reset=cycle.observe(w,self.ui(w),100.2,maintaining_scope=False,return_cost=cost)
                self.assertTrue(reset['wide_reload'])

    def test_default_three_second_window_advances_between_unchanged_frames(self):
        for continuing in (False,True):
            cycle=ReloadViewCycle(6.468)
            self.assertEqual(cycle.preaim_seconds,3.)
            if continuing:
                cycle.observe_shots([self.shot()],self.world(100.),100.)
            w=self.world(103.,2)
            timer=self.countdown(w,{0:3.25,1:3.25},progress_by_gun={
                str(i):dict(state='RELOAD',max=6.468,value=3.218) for i in (0,1)})
            for delta,wide in ((0.,True),(.249,True),(.25,False),(.35,False)):
                status=cycle.observe(w,self.ui(w),103.+delta,reload_observation=timer)
                self.assertAlmostEqual(status['remaining_seconds'],3.25-delta)
                self.assertIs(status['wide_reload'],wide)
                self.assertFalse(status['weapon_release_authorized'])
            self.assertEqual(timer['remaining_seconds_by_gun'][0],3.25)

    def test_spawn_loading_keeps_wide_until_first_mount_nears_ready(self):
        cycle=ReloadViewCycle(27.,5.)
        world=self.world(100.)
        timer=self.countdown(world,{})
        timer.update(state='reload_progress_candidate',unit_semantics_verified=False,
                     progress_by_gun={'0':{'state':'RELOAD','max':27.,'value':1.}})
        status=cycle.observe(world,self.ui(world),100.,reload_observation=timer)
        self.assertTrue(status['wide_reload'])
        self.assertFalse(status['weapon_release_authorized'])
        timer['progress_by_gun']['0']['value']=24.
        self.assertFalse(cycle.observe(world,self.ui(world),100.,reload_observation=timer)['wide_reload'])

    def test_zero_down_does_not_start_wide_confirmed_partial_input_does(self):
        c=ReloadViewCycle(27.);s=self.shot(inserted=False)
        c.observe_shots([s],self.world(100.),100.);self.assertFalse(c.status()['wide_reload'])
        s.update(input_inserted=True,input_partial=True)
        c.observe_shots([s],self.world(100.),100.);self.assertTrue(c.status()['wide_reload'])
        self.assertFalse(c.status()['weapon_release_authorized'])

    def test_nominal_duration_only_schedules_preaim_not_firing(self):
        c=self.start();w=self.world(121.9,3)
        self.assertTrue(c.observe(w,self.ui(w),121.9)['wide_reload'])
        w=self.world(122.,4);r=c.observe(w,self.ui(w),122.)
        self.assertEqual(r['reason'],'estimated_preaim_window');self.assertFalse(r['weapon_release_authorized'])

    def test_verified_countdown_overrides_estimate(self):
        c=self.start();w=self.world(123.,3)
        r=c.observe(w,self.ui(w),123.,reload_observation=self.countdown(w,{'0':15.,'1':12.}))
        self.assertTrue(r['wide_reload']);self.assertEqual(r['remaining_seconds'],15.)
        w=self.world(124.,4);r=c.observe(w,self.ui(w),124.,reload_observation=self.countdown(w,{0:4.,1:2.}))
        self.assertEqual(r['reason'],'verified_countdown_preaim_window');self.assertFalse(r['weapon_release_authorized'])

    def test_preaim_uses_first_aligned_reloading_mount_including_unfired_mounts(self):
        cycle=self.start();world=self.world(111.,3);ui=self.ui(world,('RELOAD',)*3)
        for gun in ui['guns']:gun['aim_ready_from_ui']=True
        ui['guns'][1]['unreachable']=True
        r=cycle.observe(world,ui,111.,reload_observation=self.countdown(world,{0:12.,1:.1,2:.6}))
        self.assertEqual(r['remaining_seconds'],.6)
        self.assertEqual(r['phase'],'scope_preaim')
        self.assertFalse(r['weapon_release_authorized'])

    def test_unverified_foreign_or_incomplete_countdown_not_used(self):
        for changes in ({'unit_semantics_verified':False},{'state':'reload_progress_candidate'},
                        {'own_id':99},{'context':['s',2]},{'source_frame':999},{'observed_at':99.},
                        {'remaining_seconds_by_gun':{0:0.}},{'remaining_seconds_by_gun':{0:'0',1:0.}}):
            with self.subTest(changes=changes):
                c=self.start();w=self.world(105.,3)
                r=c.observe(w,self.ui(w),105.,reload_observation=self.countdown(w,{0:0.,1:0.},**changes))
                self.assertTrue(r['wide_reload']);self.assertFalse(r['real_countdown_used'])

    def test_pre_reload_ready_does_not_immediately_reopen(self):
        c=ReloadViewCycle(27.);c.observe_shots([self.shot()],self.world(100.),100.);w=self.world(100.1,2)
        r=c.observe(w,self.ui(w,('READY','READY')),100.1,
            reload_observation=self.countdown(w,{0:0.,1:0.}),ready_reopen_allowed=True)
        self.assertTrue(r['wide_reload'])

    def test_actual_ready_reopens_early_and_learns_sampled_reload_span(self):
        c=self.start();w=self.world(110.5,3);r=c.observe(w,self.ui(w,('READY','READY')),110.5)
        self.assertEqual(r['reason'],'actual_shot_guns_ready');self.assertEqual(c.durations,[10.])
        c.observe_shots([self.shot(120.,2)],self.world(120.,4),120.);w=self.world(125.,5)
        r=c.observe(w,self.ui(w),125.);self.assertEqual(r['reason'],'estimated_preaim_window')
        self.assertEqual(r['remaining_source'],'observed_reload_edges_estimate')

    def test_duplicate_shot_and_target_change_do_not_restart_cycle(self):
        c=self.start();s=self.shot();s['target_id']=999
        c.observe_shots([s],self.world(121.,3),121.);w=self.world(122.,4)
        self.assertFalse(c.observe(w,self.ui(w),122.)['wide_reload']);self.assertEqual(c.cycle['shot_at'],100.)

    def test_other_battle_cannot_reuse_old_cycle(self):
        c=self.start();c.observe_shots([self.shot()],self.world(150.,1,2),150.)
        self.assertFalse(c.status()['wide_reload']);self.assertEqual(c.durations,[])

    def test_partial_policy_may_reopen_for_unfired_ready_guns(self):
        c=self.start();w=self.world(101.,3)
        r=c.observe(w,self.ui(w,('RELOAD','READY')),101.,ready_reopen_allowed=True)
        self.assertEqual(r['reason'],'available_unfired_guns');self.assertFalse(r['wide_reload'])
        self.assertFalse(r['weapon_release_authorized'])

    def test_latouche_first_volley_partial_ack_does_not_reopen_scope(self):
        c=ReloadViewCycle(27.,7.)
        c.observe_shots([dict(self.shot(89.97),fire_mode='salvo',aimed_ready_guns_before=[0,1,2])],
                        self.world(90.10,179),90.10)
        for seq,t,states in [(180,90.26,('RELOAD','READY','READY')),
                             (180,90.26,('RELOAD','READY','READY')),
                             (181,90.76,('RELOAD',)*3),(183,91.78,('RELOAD',)*3)]:
            w=self.world(t,seq)
            result=c.observe(w,self.ui(w,states),t,ready_reopen_allowed=True)
            self.assertTrue(result['wide_reload'],result)
        w=self.world(110.,219)
        self.assertFalse(c.observe(w,self.ui(w,('RELOAD',)*3),110.)['wide_reload'])

    def test_salvo_spare_and_partial_salvo_stay_available(self):
        for spare in (True,False):
            c=ReloadViewCycle(27.,7.)
            c.observe_shots([dict(self.shot(),fire_mode='salvo',aimed_ready_guns_before=[0] if spare else [0,1])],
                            self.world(100.),100.)
            for seq,t in [(2,100.5),(3,101.)]:
                w=self.world(t,seq)
                result=c.observe(w,self.ui(w,('RELOAD','READY')),t,ready_reopen_allowed=True)
                self.assertEqual(result['wide_reload'],not spare and seq==2)
            w=self.world(101.5,4)
            self.assertTrue(c.observe(w,self.ui(w),101.5,ready_reopen_allowed=True)['wide_reload'])

    def test_ipiranga_scope_entry_beyond_range_does_not_close_on_loaded_spares(self):
        # 2027-01-02, 861.0, 866.9 and 868.8 s. Zooming in carried the cursor
        # past 17 km and every turret became unreachable for a moment. The
        # loaded guns were taken for a fired salvo and the scope closed.
        def run(rows, t0=100.):
            c=ReloadViewCycle(27.,3.)
            c.observe_shots([dict(self.shot(),fire_mode='salvo',aimed_ready_guns_before=[0])],self.world(t0),t0)
            out=[]
            for i,(states,flags) in enumerate(rows):
                w=self.world(t0+.5*(i+1),i+2);ui=self.ui(w,states)
                for gun,(rotated,invalid,unreachable) in zip(ui['guns'],flags):
                    gun.update(rotated=rotated,invalid=invalid,unreachable=unreachable,
                               aim_ready_from_ui=rotated and not invalid and not unreachable)
                ui['ui_ready_and_aimed_gun_ids']=[g['ui_gun_id'] for g in ui['guns']
                    if g['state_name']=='READY' and g['aim_ready_from_ui']]
                out.append(c.observe(w,ui,w.game_clock,ready_reopen_allowed=True))
                self.assertFalse(out[-1]['weapon_release_authorized'])
            return [v['wide_reload'] for v in out],out[-1]['reason']
        loaded=('RELOAD','READY');fired=('RELOAD','RELOAD')
        aimed=[(True,False,False)]*2;far=[(True,False,True)]*2
        self.assertEqual(run([(loaded,aimed),(loaded,far),(loaded,far),(loaded,aimed)]),
                         ([False]*4,'available_unfired_guns'))
        # A spare that did fire still closes the scope, also beyond range.
        for flags in (aimed,far):
            self.assertEqual(run([(loaded,aimed),(loaded,far),(fired,flags)]),
                             ([False,False,True],'salvo_reload_confirmed'))
        # Out of its arc or still turning is not a range problem.
        for flags in ((False,False,False),(False,True,False),(False,True,True)):
            self.assertEqual(run([(loaded,aimed),(loaded,[flags]*2)])[0],[False,True])

    def test_trident_1484_previous_clock_cannot_hold_scope_for_a_new_reload(self):
        c = ReloadViewCycle(27., 7.)
        c.observe_shots([dict(self.shot(), aimed_ready_guns_before=[0], fire_mode='salvo')], self.world(100.), 100.)
        def sample(i, age, values):
            w = self.world(100.+age, i)
            ui = self.ui(w)
            for gun in ui['guns']:
                gun['aim_ready_from_ui'] = True
            return c.observe(w, ui, w.game_clock, reload_observation=self.countdown(w, values))
        self.assertFalse(sample(1484, .12, {0:.000629, 1:14.})['wide_reload'])
        actual = sample(1485, .63, {'0':21.53, '1':21.53})
        self.assertTrue(actual['wide_reload'])
        self.assertEqual(actual['reason'], 'preaim_reload_replaced')
        self.assertTrue(sample(1486, 1.14, {0:21., 1:21.})['wide_reload'])
        self.assertFalse(sample(1514, 15.2, {0:6.78, 1:6.78})['wide_reload'])
        notes = [v for v in c.drain_events() if v['kind']=='reload_view_preaim_cancelled']
        self.assertEqual(len(notes), 1)
        self.assertFalse(notes[0]['weapon_release_authorized'])

    def test_preserve_real_followup_and_do_not_chase_changes_in_mount_alignment(self):
        c = self.start()
        w = self.world(101., 3)
        ui = self.ui(w, ('RELOAD',)*3)
        ui['guns'][2]['aim_ready_from_ui'] = True
        self.assertFalse(c.observe(w, ui, 101., reload_observation=self.countdown(w, {0:20.,1:19.,2:.65}))['wide_reload'])
        w = self.world(101.5, 4)
        ui = self.ui(w, ('RELOAD',)*3)
        ui['guns'][0]['aim_ready_from_ui'] = True
        self.assertFalse(c.observe(w, ui, 101.5, reload_observation=self.countdown(w, {0:19.,1:18.,2:.15}))['wide_reload'])
        w = self.world(102., 5)
        ui = self.ui(w, ('RELOAD','RELOAD','READY'))
        active = c.observe(w, ui, 102., ready_reopen_allowed=True,
                           reload_observation=self.countdown(w, {0:18.5,1:17.5,2:0.}))
        self.assertEqual(active['reason'], 'available_unfired_guns')
        self.assertFalse(active['wide_reload'])

    def test_missing_countdown_reverts_to_labeled_estimate(self):
        c=self.start();w=self.world(105.,3)
        c.observe(w,self.ui(w),105.,reload_observation=self.countdown(w,{0:20.,1:20.}))
        w=self.world(106.,4);r=c.observe(w,self.ui(w),106.)
        self.assertFalse(r['real_countdown_used']);self.assertIn('shotDelay',r['remaining_source'])

    def test_loaded_unaligned_gun_keeps_wide_view(self):
        c=self.start();w=self.world(101.,3);ui=self.ui(w,('RELOAD','READY'))
        ui['ui_ready_and_aimed_gun_ids']=[]
        r=c.observe(w,ui,101.,ready_reopen_allowed=True)
        self.assertTrue(r['wide_reload'])
        self.assertFalse(r['weapon_release_authorized'])


if __name__=='__main__':unittest.main()
