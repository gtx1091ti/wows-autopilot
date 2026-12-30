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
