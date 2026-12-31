"""Order-owned full/opportunistic policy and independent in-flight feedback."""
import copy
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests.test_main_weapon_executor import DecisionStub
from tests.test_windows_input import Clock, FakeBackend
from wows_autopilot.main_fire_policy import MainFirePolicy, MAIN_GUN_IDS
from wows_autopilot.main_weapon_executor import MainWeaponExecutor
from wows_autopilot.windows_input import BoundedInput


def ui_for(sequence,now,*,loaded=MAIN_GUN_IDS,aimed=None,blocked=(),destroyed=()):
    aimed=loaded if aimed is None else aimed
    guns=[]
    for i in MAIN_GUN_IDS:
        state=8 if i in destroyed else 1 if i in loaded else 3
        aligned=i not in blocked and (i in aimed or state==3)
        guns.append({'ui_gun_id':i,'state_code':state,'state_name':{1:'READY',3:'RELOAD',8:'DESTROYED'}[state],
                     'aim_ready_from_ui':aligned,'rotated':aligned,'invalid':i in blocked,'unreachable':i in blocked})
    return {'state':'decoded_ui_observation','build':'13699633','missing':[],'context':'s/1',
            'source_frame':sequence,'observed_at':now,'guns':guns,'ready_ui_gun_ids':list(loaded),
            'ui_ready_and_aimed_gun_ids':[i for i in loaded if i in aimed and i not in blocked]}


def proposal(sequence,now,target=7,side=1):
    return {'status':'planning_proposal','battleId':'s/1','sourceSequence':sequence,'issuedAt':now,'expiresAt':now+1.5,
            'tactical':{'side':side,'target':str(target)},'strategy':{'mode':'sustain_duel'},
            'execution':{'fireTarget':str(target)}}


class MainFirePolicyTests(unittest.TestCase):
    def test_defensive_posture_does_not_wait_for_last_reloading_mounts(self):
        p=proposal(3,20.)
        p['strategy']['postureTrim']={'target':'7','reason':'slow_hold'}
        w=NS(source_session='s',battle_serial=1,sequence=3,game_clock=20.,own_id=1)
        reload=dict(state='decoded_reload_observation',unit_semantics_verified=True,
                    context=('s',1),own_id=1,source_frame=3,observed_at=20.,
                    remaining_seconds_by_gun={512:1.,768:1.})
        def check():
            return MainFirePolicy().refresh(p,w,ui_for(3,20.,loaded=(0,256)),20.,
                target_id=7,order_expires_at=21.,reload_observation=reload)
        self.assertEqual(check()['reason'],'defensive_partial_ready')
        self.assertTrue(check()['may_prepare_final'])
        p['strategy']['postureTrim']['target']='8'
        self.assertFalse(check()['may_prepare_final'])

    def refresh(self,p,now,sequence=1,*,target=7,ui=None,reload=None):
        world=NS(source_session='s',battle_serial=1,sequence=sequence,game_clock=now,own_id=1)
        return p.refresh(proposal(sequence,now,target),world,ui or ui_for(sequence,now),now,
                         target_id=target,order_expires_at=now+1.5,reload_observation=reload)

    def test_unbound_board_and_incomplete_catalogue_are_not_fire_evidence(self):
        for pid in (False, None, '4074714928', -1, 999999):
            with self.subTest(pid=pid):
                ui=dict(ui_for(1,100.),own_parameter_id=pid)
                self.assertFalse(self.refresh(MainFirePolicy(),100.,ui=ui)['may_prepare_final'])
        for board in ([{'barrels':1}]*16,[{'barrels':n} for n in (1,2,1,2)]):
            with patch('wows_autopilot.fleet_weapons.battery',return_value={'main':board}):
                self.assertFalse(self.refresh(MainFirePolicy(),100.)['may_prepare_final'])

    def test_opportunistic_single_barrel_banks_never_require_an_extra_turret(self):
        with patch('wows_autopilot.main_fire_policy.fire_preferences',return_value=(4,1)):
            for count in (1,2,3,4):
                ids=MAIN_GUN_IDS[:count]
                ui=ui_for(1,100.,loaded=ids,blocked=MAIN_GUN_IDS[count:])
                r=self.refresh(MainFirePolicy(),100.,ui=ui)
                self.assertTrue(r['may_prepare_final'])
                self.assertEqual(r['ready_aligned_gun_ids'],list(ids))
                self.assertEqual(r['minimum_ready_guns'],count)
            # An explicit combined wait still requires the remaining guns.
            timer=dict(state='decoded_reload_observation',unit_semantics_verified=True,context=['s',1],
                       source_frame=1,own_id=1,observed_at=100.,remaining_seconds_by_gun={512:.5,768:.7})
            r=self.refresh(MainFirePolicy(),100.,ui=ui_for(1,100.,loaded=(0,256)),reload=timer)
            self.assertFalse(r['may_prepare_final'])
            self.assertEqual(r['minimum_ready_guns'],4)
            self.assertEqual(r['reason'],'bounded_wait_for_combined_salvo')

    def test_all_operational_ready_prefers_full_even_after_target_switch(self):
        p=MainFirePolicy();r=self.refresh(p,100.)
        self.assertEqual(r['mode'],'full');self.assertEqual(r['minimum_ready_guns'],4);self.assertTrue(r['may_prepare_final'])
        r=self.refresh(p,100.5,2,target=8)
        self.assertEqual(r['mode'],'full');self.assertEqual(r['ready_aligned_gun_ids'],list(MAIN_GUN_IDS))

    def test_unknown_eta_releases_observed_ready_mounts(self):
        p=MainFirePolicy()
        for seq,now in enumerate((100.,101.,102.),1):
            r=self.refresh(p,now,seq,ui=ui_for(seq,now,loaded=(0,256)))
            self.assertTrue(r['may_prepare_final'])
        self.assertEqual(r['mode'],'opportunistic');self.assertEqual(r['minimum_ready_guns'],2)
        self.assertEqual(r['wait_started_at'],100.);self.assertIsNone(r['verified_missing_reload_seconds'])
        self.assertFalse(r['static_traverse_eta_used'])

    def test_maneuver_side_changes_invalidate_candidates_without_restarting_same_target_wait(self):
        p=MainFirePolicy()
        revisions=[]
        for sequence,side in enumerate((1,-1,1,-1),1):
            now=100.+sequence-1
            world=NS(source_session='s',battle_serial=1,sequence=sequence,game_clock=now,own_id=1)
            report=p.refresh(proposal(sequence,now,side=side),world,
                ui_for(sequence,now,aimed=(0,256),blocked=(512,768)),now,
                target_id=7,order_expires_at=now+1.5)
            self.assertEqual(report['wait_started_at'],100.)
            self.assertTrue(report['may_prepare_final'])
            revisions.append(report['revision'])
        self.assertEqual(len(set(revisions)),4)
        changed=self.refresh(p,104.,5,target=8,ui=ui_for(5,104.,loaded=(0,256)))
        self.assertTrue(changed['may_prepare_final'])
        self.assertEqual(changed['wait_started_at'],104.)

    def test_one_ready_mount_is_allowed_after_bounded_wait_not_permanently_suppressed(self):
        p=MainFirePolicy();r=self.refresh(p,100.,ui=ui_for(1,100.,loaded=(512,),blocked=(0,256,768)))
        self.assertTrue(r['may_prepare_final'])
        r=self.refresh(p,102.,2,ui=ui_for(2,102.,loaded=(512,),blocked=(0,256,768)))
        self.assertEqual(r['mode'],'opportunistic');self.assertEqual(r['minimum_ready_guns'],1)
        self.assertEqual(r['ready_aligned_gun_ids'],[512]);self.assertTrue(r['may_prepare_final'])

    def test_verified_near_reload_waits_but_long_reload_does_not(self):
        p=MainFirePolicy();r={'state':'decoded_reload_observation','unit_semantics_verified':True,'context':['s',1],
            'source_frame':1,'own_id':1,'observed_at':100.,'remaining_seconds_by_gun':{512:1.,768:1.5}}
        result=self.refresh(p,100.,ui=ui_for(1,100.,loaded=(0,256)),reload=r)
        self.assertFalse(result['may_prepare_final']);self.assertEqual(result['verified_missing_reload_seconds'],1.5)
        p=MainFirePolicy();r['remaining_seconds_by_gun']={512:20.,768:25.}
        result=self.refresh(p,100.,ui=ui_for(1,100.,loaded=(0,256)),reload=r)
        self.assertEqual(result['mode'],'opportunistic');self.assertTrue(result['may_prepare_final'])

    def test_reload_countdown_does_not_claim_turning_time_for_unaligned_mount(self):
        p=MainFirePolicy();r={'state':'decoded_reload_observation','unit_semantics_verified':True,'context':['s',1],
            'source_frame':1,'own_id':1,'observed_at':100.,'remaining_seconds_by_gun':{512:0.,768:0.}}
        result=self.refresh(p,100.,ui=ui_for(1,100.,loaded=MAIN_GUN_IDS,aimed=(0,256),blocked=(512,768)),reload=r)
        self.assertIsNone(result['verified_missing_reload_seconds']);self.assertTrue(result['may_prepare_final'])

    def test_missing_or_stale_ui_never_authorizes_policy(self):
        p=MainFirePolicy();ui=ui_for(1,99.)
        self.assertFalse(self.refresh(p,100.,ui=ui)['may_prepare_final'])
        ui=ui_for(1,100.);ui['guns']=ui['guns'][:2]
        self.assertFalse(self.refresh(p,100.,ui=ui)['may_prepare_final'])

    def test_opportunity_does_not_override_strategic_target_or_withheld_fire(self):
        p=MainFirePolicy();world=NS(source_session='s',battle_serial=1,sequence=1,own_id=1)
        with self.assertRaises(ValueError):p.refresh(proposal(1,100.,8),world,ui_for(1,100.),100.,target_id=7,order_expires_at=101.)
        order=proposal(1,100.);order['strategy']['withholdMainForEmergency']=True
        self.assertFalse(p.refresh(order,world,ui_for(1,100.),100.,target_id=7,order_expires_at=101.)['may_prepare_final'])


class OrderedActorFireTests(unittest.TestCase):
    def fixture(self):
        clock=Clock();backend=FakeBackend();io=BoundedInput(backend,lambda:clock.now,clock.sleep)
        actor=MainWeaponExecutor(DecisionStub(),max_shots=5,minimum_ready_guns=4,clock=lambda:clock.now)
        return NS(clock=clock,backend=backend,io=io,actor=actor)

    def observe(self,f,sequence,mono,*,loaded=MAIN_GUN_IDS,aimed=None,target=7,error=(0.,0.)):
        f.clock.now=mono;now=100+mono
        f.world=NS(source_session='s',battle_serial=1,sequence=sequence,game_clock=now,own_id=1,
                   ships=[NS(entity_id=target,hp=1000.)])
        f.frame={'session':'s','battle_serial':1,'sequence':sequence,'game_clock':now,
                 'ribbon_capture':{'registered':True,'events':[]}}
        f.ui=ui_for(sequence,now,loaded=loaded,aimed=aimed)
        f.actor.refresh_fire_policy(proposal(sequence,now,target),f.world,f.ui,now,target_id=target,order_expires_at=now+1.5)
        lead=f.actor.synchronize(('s',1,target),now) or {'context':('s',1),'target_id':target,'observed_at':now,
            'flight_time_s':5.,'final':False,'aim_part':'superstructure'}
        prepared={'context':('s',1),'target_id':target,'state':'structured_aim_ready',
            'motion':{'history_span_s':5.,'observed_at':now},'lead':lead,'flight_time_game_s':5.,
            'measurement':{'observed_game_clock':now,'read_started_game_clock':now},'error_ui_pixels':error}
        f.actor.observe(prepared,f.world,f.frame,f.ui,sequence,now,anchor_game=now,anchor_monotonic=mono)

    def partial_candidate(self,f,ids=(0,256)):
        self.observe(f,1,.2,loaded=ids)
        self.observe(f,2,1.2,loaded=ids)
        self.observe(f,3,2.2,loaded=ids)
        self.observe(f,4,2.4,loaded=ids)
        self.assertIsNotNone(f.actor.candidate)

    def test_candidate_freezes_per_order_minimum_and_exact_gun_set(self):
        f=self.fixture();self.partial_candidate(f)
        candidate=f.actor.candidate
        self.assertEqual(candidate['minimum_ready_guns'],2);self.assertEqual(f.actor.minimum_ready_guns,4)
        def relax(_):
            candidate['minimum_ready_guns']=1;candidate['fire_policy']['minimum_ready_guns']=1
        shot=f.actor.commit(f.io,relax,fire_mode='salvo')
        self.assertFalse(shot['input_inserted']);self.assertEqual(f.backend.events,[])
        self.assertIn('policy changed',shot['input_deferral_reason'])

    def test_same_target_policy_revision_keeps_continuous_final_trajectory(self):
        f=self.fixture();self.observe(f,1,.2,error=(200.,0.))
        self.assertTrue(f.actor.moving);pending=f.actor.pending
        key=f.actor.cadence.trajectory.key;goal=f.actor.cadence.trajectory.goal
        f.clock.now=.3;world=NS(source_session='s',battle_serial=1,sequence=2,game_clock=100.3,own_id=1)
        f.actor.refresh_fire_policy(proposal(2,100.3,side=-1),world,ui_for(2,100.3),100.3,target_id=7,order_expires_at=101.8)
        self.assertIs(f.actor.pending,pending);self.assertTrue(f.actor.moving)
        self.assertEqual(f.actor.cadence.trajectory.key,key);self.assertEqual(f.actor.cadence.trajectory.goal,goal)
        f.actor.tick(f.io,.3)
        self.assertTrue(any(e[0]=='move_relative' for e in f.backend.events))

    def test_explicit_new_opportunity_policy_cannot_relax_reserved_full_candidate(self):
        f=self.fixture();self.observe(f,1,.2);self.observe(f,2,.4)
        self.assertIsNotNone(f.actor.candidate);pending=f.actor.pending;preserved=[]
        def change_policy(_):
            world=NS(source_session='s',battle_serial=1,sequence=3,game_clock=100.4,own_id=1)
            reload={'state':'decoded_reload_observation','unit_semantics_verified':True,'context':['s',1],
                'source_frame':3,'own_id':1,'observed_at':100.4,'remaining_seconds_by_gun':{256:25.,512:25.,768:25.}}
            policy=f.actor.refresh_fire_policy(proposal(3,100.4),world,ui_for(3,100.4,loaded=(0,)),100.4,
                target_id=7,order_expires_at=101.9,reload_observation=reload)
            self.assertEqual(policy['mode'],'opportunistic');self.assertEqual(policy['minimum_ready_guns'],1)
            preserved.append(f.actor.pending is pending)
        shot=f.actor.commit(f.io,change_policy,fire_mode='salvo')
        self.assertEqual(preserved,[True]);self.assertFalse(shot['input_inserted']);self.assertEqual(f.backend.events,[])
        self.assertIn('policy changed',shot['input_deferral_reason']);self.assertTrue(shot['reservation_consumed'])

    def test_single_mount_opportunity_has_frozen_nonempty_expected_set(self):
        f=self.fixture();self.partial_candidate(f,(512,))
        shot=f.actor.commit(f.io,lambda _:None,fire_mode='salvo')
        self.assertEqual(shot['minimum_ready_guns'],1);self.assertEqual(shot['aimed_ready_guns_before'],[512])
        self.assertEqual(shot['fire_policy']['mode'],'opportunistic');self.assertEqual(shot['requested_clicks'],2)

    def test_remaining_ready_mounts_can_fire_while_previous_projectiles_are_inflight(self):
        f=self.fixture();self.partial_candidate(f);reservations=[]
        first=f.actor.commit(f.io,lambda s:reservations.append(s['number']),fire_mode='salvo')
        # First pair's real RELOAD states are observed; the other pair is now
        # loaded and aligned. Flight+3 is deliberately nowhere near complete.
        self.observe(f,5,2.9,loaded=(512,768))
        self.assertIsNone(f.actor.candidate)
        self.observe(f,6,3.1,loaded=(512,768))
        self.assertIsNotNone(f.actor.candidate)
        second=f.actor.commit(f.io,lambda s:reservations.append(s['number']),fire_mode='salvo')
        self.assertEqual(reservations,[1,2]);self.assertEqual(len(f.actor.inflight_shots),2)
        self.assertIs(f.actor.active_shot,first)
        self.assertLess(second['input_game_clock'],first['input_game_clock']+first['flight_time_s'])
        self.assertEqual(second['aimed_ready_guns_before'],[512,768])
        self.assertEqual(first['overlapping_shot_numbers'],[2]);self.assertFalse(first['ribbon_attribution_exclusive'])
        # Both pending windows see this same secondary ribbon, explicitly
        # shared evidence; one global last_frame must not starve the second.
        f.world.sequence=f.frame['sequence']=9;f.world.game_clock=f.frame['game_clock']=105.6
        f.world.ships[0].hp=900.
        f.frame['ribbon_capture']['events']=[{'sequence':1,'ribbon_id':13,'game_clock':105.5}]
        f.actor.observe_frame(f.world,f.frame,ui_for(9,105.6,loaded=()),105.6)
        self.assertEqual(first['minimum_hp_after'],900.);self.assertEqual(second['minimum_hp_after'],900.)
        self.assertEqual(len(first['ribbon_events']),1);self.assertEqual(len(second['ribbon_events']),1)
        f.world.sequence=f.frame['sequence']=10;f.world.game_clock=f.frame['game_clock']=110.5
        f.actor.observe_frame(f.world,f.frame,ui_for(10,110.5,loaded=()),110.5)
        self.assertIs(f.actor.active_shot,second)
        f.world.sequence=f.frame['sequence']=11;f.world.game_clock=f.frame['game_clock']=113.3
        f.actor.observe_frame(f.world,f.frame,ui_for(11,113.3,loaded=()),113.3)
        self.assertIsNone(f.actor.active_shot)

    def test_same_ready_snapshot_after_input_cannot_refire_unconfirmed_guns(self):
        f=self.fixture();self.partial_candidate(f)
        f.actor.commit(f.io,lambda _:None,fire_mode='salvo')
        self.observe(f,5,2.9,loaded=(0,256))
        self.assertEqual(f.actor.fire_policy_report['ready_aligned_gun_ids'],[])
        self.assertIsNone(f.actor.candidate)

    def test_terminal_plural_closes_all_pending_without_exclusive_ribbon_claim(self):
        f=self.fixture();self.partial_candidate(f);f.actor.commit(f.io,lambda _:None,fire_mode='salvo')
        self.observe(f,5,2.9,loaded=(512,768));self.observe(f,6,4.9,loaded=(512,768));self.observe(f,7,5.1,loaded=(512,768))
        f.actor.commit(f.io,lambda _:None,fire_mode='salvo')
        f.frame['probe_sampling']={'capture_limits':{'id':'multi'}}
        f.frame['visible_ships']=[{'uiId':7,'alive':0}];f.frame['components']={'visible_entities':{'7':{'health':{'isAlive':False}}}}
        f.world.ships[0].hp=None
        terminal={'recognized':True,'state':'battle_inactive_outcome_unverified','context':['s',1],
                  'capture_id':'multi','last_sequence':f.world.sequence}
        result=f.actor.finalize_terminal_observations(f.world,f.frame,f.ui,terminal)
        self.assertEqual([s['number'] for s in result],[1,2]);self.assertIsNone(f.actor.active_shot)
        self.assertTrue(all(s['outcome_truncated_by_battle_end'] and not s['ribbon_attribution_exclusive'] for s in result))


if __name__=='__main__':unittest.main()
