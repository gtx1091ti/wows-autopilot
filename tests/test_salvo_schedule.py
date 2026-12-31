"""Interrupted and overlapping reload clocks with a fake backend only."""
from dataclasses import replace
from unittest import TestCase
from tests import test_reload_coverage as coverage, test_training_scope as scoped
from wows_autopilot.training_profile import (FULL, RAPID, SHORT, ASYMMETRIC, training_profile_limits,
                                                validate_profile_capture)
from wows_autopilot.fire_budget import validate_trial_fire_scope
from wows_autopilot.ship_identity import PORT_SHIPS
from wows_autopilot.fleet_weapons import gun_count
from wows_autopilot.sight_drift import TriggerAlignment


class SharedSalvoTests(TestCase):
    def setUp(self,parameter=None):
        self.h = h = coverage.CoverageTests()
        h.setUp(parameter)
        self.actor, self.series = h.a, h.series
        self.series.combined = True

    def test_new_observation_can_start_at_middle_without_first_pair(self):
        for pid in PORT_SHIPS:
            with self.subTest(ship=pid):
                self.setUp(pid)
                self.h.begin(param=pid)
                self.h.feed(100.889,6,param=pid)
                self.h.serve(100.902)
                event, = self.h.pairs()
                self.assertEqual((event['entry'],event['pair']),('middle',1))
                self.assertEqual(len(event['ids']),gun_count(pid))
                self.assertAlmostEqual(event['checks'][0],100.910)
                self.assertAlmostEqual(event['checks'][1],100.940)
                self.h.serve(100.92)
                self.assertEqual(len(self.h.f.reserved),1)
                self.assertFalse(self.actor.pending_gun_ids)

    def test_miss_first_never_means_relaxing_the_middle_check(self):
        for reason in ('expiry','ray','helm','lock','trajectory','map','stop','partial','late','allowance'):
            with self.subTest(reason=reason):
                self.setUp()
                self.h.begin()
                self.h.feed(100.889,6,err=6. if reason=='ray' else 0.)
                if reason=='expiry':self.h.rt.training_gate.lease.effective_expires_at=100.94
                if reason=='helm':self.actor.on_navigation_input()
                if reason=='lock':self.h.rt.lock.semantics_verified=False
                if reason=='trajectory':self.actor.cadence.state='moving'
                if reason=='map':self.actor.core.clear=False
                if reason=='stop':self.actor.stop()
                if reason=='partial':self.actor.shots.append(dict(input_inserted=True,input_game_clock=100.85))
                if reason=='allowance':self.actor.max_shots=1
                self.h.serve(100.93 if reason=='late'else 100.903)
                self.assertFalse(self.h.pairs())
                self.assertFalse(self.h.f.reserved)

    def test_first_fresh_middle_entry_uses_current_solution_immediately(self):
        self.h.begin()
        self.h.feed(100.876,6)
        self.h.serve(100.879)
        q,=self.h.pairs()
        self.assertEqual((q['entry'],q['pair']),('catchup',1))
        self.assertLess(q['checks'][0],100.89)
        self.assertAlmostEqual(q['checks'][1]-q['checks'][0],.030)
        self.h.feed(100.930,7)
        self.h.serve(100.932)
        self.assertEqual(len(self.h.pairs()),1)

    def test_late_first_review_can_use_only_a_fresh_unclaimed_middle(self):
        self.h.begin()
        self.h.feed(100.857,6)
        old=self.series._review
        def review(*args):
            outcome=old(*args)
            self.h.f.clock.now+=.003
            return outcome
        self.series._review=review
        self.h.serve(100.858)
        q,=self.h.pairs()
        self.assertEqual(q['entry'],'catchup')
        self.assertEqual(self.actor.reserved_events,1)
        self.assertTrue(all(q['review'].values()))

    def test_last_two_reservations_preserve_the_terminal_pair(self):
        self.actor.max_shots=2
        self.h.begin()
        self.h.serve(100.844)
        self.assertFalse(self.h.pairs())
        self.h.feed(100.889,6)
        self.h.serve(100.905)
        self.h.feed(100.949,7)
        self.h.f.clock.now=100.971
        self.assertTrue(self.actor.poll_trigger(('s',1,7),7,100.971))
        self.h.f.fire()
        self.assertEqual((len(self.h.f.reserved),self.actor.reserved_events),(2,2))

    def test_earlier_regular_input_covers_one_slot_and_not_the_rest(self):
        self.h.begin()
        self.actor.shots.append(dict(input_inserted=True,input_sequence_complete=True,
            input_game_clock=100.849,last_input_game_clock=100.88,context=['s',1],target_id=7,
            aimed_ready_guns_before=[768]))
        self.actor._trigger_returned=100.891
        self.h.serve(100.851)
        self.assertFalse(self.h.pairs())
        self.h.feed(100.896,6)
        self.h.serve(100.902)
        e,=self.h.pairs()
        self.assertEqual((e['pair'],e['entry']),(1,'shared'))
        self.assertTrue(all(e['review'].values()))
        self.assertFalse(self.actor.pending_gun_ids)

    def test_verified_neighbour_changes_timing_and_clearance_only(self):
        hints={0:101.,256:101.143,512:101.143,768:101.143}
        self.h.begin(when=hints)
        self.h.serve(100.844)
        self.h.feed(100.895,6,when=hints)
        self.h.serve(100.904)
        seen=[]
        callback=self.actor.core.check_release
        def check(*args,**kw):
            seen.append(tuple(kw.get('due_gun_ids',())))
            return callback(*args,**kw)
        self.actor.core.check_release=check
        self.h.feed(100.949,7,when=hints)
        edge=self.actor._edge
        self.assertEqual(edge.ids,(0,))
        self.assertEqual(edge.following[0].ids,(256,512,768))
        self.assertEqual(seen,[(0,),(256,512,768)])
        self.assertFalse(self.actor.poll_trigger(('s',1,7),7,100.969))
        at=self.actor._staged[0]
        self.assertAlmostEqual(at,101.143-.150-.006)
        self.h.f.clock.now=at
        self.assertTrue(self.actor.poll_trigger(('s',1,7),7,at))
        shot=self.h.f.fire()
        self.assertEqual(shot['timed_gun_ids'],[0])
        self.assertEqual(self.actor.pending_gun_ids,{0})
        self.assertFalse(shot['reload_transition_verified'])

    def test_clear_lines_must_not_be_pooled_between_banks(self):
        hints={0:101.,256:101.143,512:101.143,768:101.143}
        for masked in ((0,), (256,512,768)):
            with self.subTest(masked=masked):
                self.setUp()
                self.h.begin(when=hints)
                self.h.feed(100.895,6,when=hints)
                callback=self.actor.core.check_release
                def check(*args,**kw):
                    out=callback(*args,**kw)
                    if tuple(kw.get('due_gun_ids',()))==masked:
                        out['conditions']['verified_mount_clearance']=False
                    return out
                self.actor.core.check_release=check
                self.h.feed(100.949,7,when=hints)
                self.assertIsNone(self.actor.candidate)
                self.assertIsNone(self.actor._staged)
                self.assertFalse(self.h.f.reserved)

    def test_slow_salvo_wait_and_unaligned_mounts_stay_separate(self):
        hints={0:101.,256:101.143,512:101.143,768:101.143}
        self.h.begin(when=hints,period=24.)
        self.h.serve(100.848)
        self.assertIsNone(self.actor._edge)
        self.assertFalse(self.h.pairs())
        self.setUp()
        self.h.begin(when=hints,off=(512,768))
        edge=self.actor._edge
        self.assertEqual(self.series.shared_mounts(edge),(0,256))
        self.h.feed(100.895,6,when=hints)
        # A newly unmasked mount changes membership. Wait for the second
        # independent aligned read of that entire coincident bank.
        self.assertEqual(self.actor._edge.following,())
        self.h.feed(100.947,7,when=hints)
        self.assertEqual(self.actor._edge.following[0].ids,(256,512,768))
        self.setUp()
        self.h.begin(period=24.)
        self.h.serve(100.848)
        self.assertEqual(len(self.h.pairs()[0]['ids']),4)

    def test_protect_only_already_aligned_sight_and_only_if_feedback_cannot_arrive(self):
        hint=TriggerAlignment(.054,.054,(1.81,0.),(1.96,0.),protect_feedback=True)
        def keep(obj,rate=None):
            return obj.reserve_for_review(rate,.052,.005,.030,3.21,.020)
        self.assertTrue(keep(hint))
        self.assertFalse(keep(replace(hint,press_in=.125)))
        self.assertFalse(keep(replace(hint,ray=(3.22,0.))))
        self.assertFalse(keep(replace(hint,ray=(2.3,0.))))
        self.assertFalse(keep(replace(hint,centre=(3.22,0.))))
        self.assertFalse(keep(hint,(32.,0.)))
        self.assertFalse(keep(replace(hint,protect_feedback=False)))


class DrillBudgetTests(TestCase):
    def test_torpedo_handoff_counts_the_advance_ledger(self):
        from types import SimpleNamespace as NS
        from tests import test_knife_gunnery as knife
        from wows_autopilot.fire_budget import main_reservations
        self.assertEqual(main_reservations(NS(shots=[{}])),1)
        fixture=knife.SightTests().rig(far=True)
        actor=fixture.rt.actor
        actor.shots=[{},{}]
        actor.reload_coverage=NS(reserved=2)
        self.assertEqual(main_reservations(actor),actor.max_shots)
        fixture.rt._drive_weapon(fixture.io,None,False,True)
        fixture.rt._drive_main_battery.assert_not_called()
        fixture.rt.acquisition.return_to_wide.assert_called_once()

    def test_only_explicit_private_salvo_profile_changes_the_ceiling(self):
        for profile, cap in [(SHORT,8),(FULL,40),(ASYMMETRIC,400),(RAPID,192)]:
            self.assertEqual(training_profile_limits(profile)['max_clicks'],cap)
        limits=dict(id='capture-1',purpose=FULL,wall_seconds=680,samples=1400)
        self.assertEqual(validate_profile_capture(RAPID,limits).max_fire_events,96)
        for wrong in (ASYMMETRIC,None,'static_aim_lab'):
            with self.assertRaises(ValueError):
                validate_profile_capture(RAPID,dict(limits,purpose=wrong))
        args=dict(profile=RAPID, capture_purpose=FULL, fire_modes=('salvo',),max_fire_events=96,max_clicks=192)
        fixture=scoped.TrainingScopeTests().fixture
        obj,world,f,plan=fixture(**args)
        f['probe_sampling']['capture_limits']=limits
        obj.observe(world,f,now_game=100.,now_monotonic=50.)
        for changed in (dict(max_clicks=193),dict(max_fire_events=97),dict(profile=FULL),
                         dict(fire_modes=('single',)),dict(allowed_actions=('fire','navigation','torpedo_trial'))):
            with self.assertRaises(ValueError):
                fixture(**{**args,**changed})
        plan.update(training_profile=RAPID,capture_limits=limits,authorized_fire_modes=['salvo'],max_main_fire_clicks=192,
                    full_battle_training_authorized=True,firing_allowed=True)
        with self.assertRaises(ValueError):
            validate_trial_fire_scope(plan,96,'salvo',96,profile=RAPID)
        plan['rapid_main_training_authorized']=True
        self.assertEqual(validate_trial_fire_scope(plan,96,'salvo',96,profile=RAPID)['maximum_clicks'],192)
