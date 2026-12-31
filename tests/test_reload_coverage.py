"""One explicitly enabled firing opportunity, using an offline clock and mock mouse."""
from types import SimpleNamespace as NS
from unittest import TestCase
from tests import test_main_reload_edge as fixtures
from wows_autopilot.reload_coverage import RapidSalvoCoverage, PairWindow
from wows_autopilot.ship_identity import PORT_SHIPS
from wows_autopilot.fleet_weapons import gun_count

class CoverageTests(TestCase):
    def setUp(self,parameter=None):
        f=fixtures.TimedInputTests()
        f.setUp(parameter)
        a=f.actor
        self.f,self.a=f,a
        a.core.selection=a.core.selection_at=None
        a.poll_reload_edge=True
        self.series=a.reload_coverage=RapidSalvoCoverage(sleep=f.clock.sleep)
        self.rt=NS(actor=a,observation_subject=('s',1,7),lock=NS(semantics_verified=True,target_id=7),
                   allow_fire=True,mode='aim',input_handoff=None,fire_mode='salvo',reserve=f.reserved.append,
                   training_gate=NS(lease=NS(effective_expires_at=102.,deadline_monotonic=102.),current=lambda d:True),
                   exchange=NS(after_press=lambda ctx,t:True),decision={},
                   controller=NS(_require_foundation_execution=lambda *a,**kw:None,
                                 observe_live_weapon_ranges=lambda *a:{'main_release_blocked_by_range':False}))

    def feed(self,t,tick,**kw):
        kw.setdefault('period',2.2572)
        self.f.feed(t,tick,continuous=True,**kw)
        self.f.world.ships[0].alive=True
        self.rt.world=self.rt.training_gate.world=self.f.world
        self.rt.frame=self.rt.training_gate.frame=dict(session='s',battle_serial=1,sequence=tick)
        self.packet=dict(source_frame=tick,projection_tick=tick,capture_id='cap')

    def begin(self,**kw):
        for k,t in enumerate((100.61,100.666,100.72,100.774,100.826),1):
            self.feed(t,k,**kw)

    def serve(self,at):
        self.f.clock.now=max(at,self.f.clock.now)
        self.series.service(self.rt,self.f.io,self.packet)

    def pairs(self):
        return [e for e in self.a.events if e['kind']=='coverage_pair']

    def test_checked_six_presses_using_one_loading_cycle_and_real_reservations(self):
        self.begin()
        self.serve(100.8259)
        self.assertFalse(self.pairs())
        self.serve(100.844)
        self.assertEqual(len(self.pairs()),1)
        self.assertFalse(self.a.pending_gun_ids)
        self.assertFalse(self.a.shots)
        self.serve(100.903) # same packet is never permission to click again
        self.assertEqual(len(self.pairs()),1)
        self.feed(100.895,6)
        self.serve(100.905)
        self.assertEqual(len(self.pairs()),2)
        self.assertEqual(self.a.reserved_events,2)
        self.feed(100.949,7)
        self.f.clock.now=100.971
        self.assertTrue(self.a.poll_trigger(('s',1,7),7,100.971))
        shot=self.f.fire()
        times=[t for q in self.pairs() for t in q['checks']]+[v['checked_game_clock']for v in shot['input_press_checks']]
        for t,want in zip(times[:4],(.85,.88,.91,.94)):
            self.assertAlmostEqual(t,100+want)
        self.assertTrue(times[-2]<101.<=times[-1])
        self.assertLessEqual(max(b-a for a,b in zip(times,times[1:])),.045)
        self.assertEqual(len(self.f.reserved),self.a.reserved_events)
        self.assertEqual(self.a.reserved_events,3)
        self.assertEqual(len(self.a.shots),1)
        self.assertEqual(set(shot['timed_gun_ids']),self.a.pending_gun_ids)
        self.assertTrue(all(q['progress']['mouse_downs_confirmed']==2 and q['progress']['mouse_ups_confirmed']==2 for q in self.pairs()))
        self.assertFalse(self.f.io.held)

    def test_timing_cannot_transfer_to_other_guns_or_recovered_locks(self):
        for key in ('target','ammo','clock','mount','low','marker','changed','helm','pause','stop','order','fire','blocker'):
            with self.subTest(key=key):
                self.setUp()
                self.begin()
                self.serve(100.846)
                kw={'target':8} if key=='target' else {'due':101.12} if key=='clock' else {'off':(0,)} if key=='mount' else {}
                self.feed(100.895,6,**kw)
                if key=='ammo':self.a._edge=None
                if key=='low':self.rt.lock.semantics_verified=False
                if key=='marker':self.packet['projection_tick']+=1
                if key=='changed':self.rt.world.sequence+=1
                if key=='helm':self.a.on_navigation_input()
                if key=='pause':self.rt.input_handoff='operator'
                if key=='stop':self.a.stop()
                if key=='order':self.rt.training_gate.lease.effective_expires_at=100.913
                if key=='fire':self.rt.allow_fire=False
                if key=='blocker':self.a.set_release_blocker('slot','hold')
                self.serve(100.905)
                self.assertEqual(len(self.pairs()),1)
                self.assertEqual(len(self.f.reserved),1)
                self.assertFalse(self.f.io.held)

    def test_cancel_on_second_down_does_not_refund_or_retry(self):
        self.begin()
        def revoke():
            if self.f.clock.now>=100.874:
                self.rt.lock.semantics_verified=False
        self.f.clock.callback=revoke
        self.serve(100.845)
        self.assertEqual(len(self.pairs()),1)
        event=self.pairs()[0]
        self.assertEqual(event['state'],'revoked')
        self.assertEqual(event['progress']['mouse_downs_confirmed'],1)
        self.assertEqual(event['progress']['mouse_ups_confirmed'],1)
        self.assertFalse(self.f.io.held)
        self.rt.lock.semantics_verified=True
        self.feed(100.895,6)
        self.serve(100.905)
        self.assertEqual(self.a.reserved_events,1)

    def test_new_read_after_second_down_can_cover_middle_even_before_mouse_up(self):
        self.begin()
        self.serve(100.845)
        q=self.pairs()[0]
        t=q['checks'][1]+.004
        self.assertLess(t,q['done'])
        self.feed(t,6)
        self.serve(100.903)
        self.assertEqual(len(self.pairs()),2)
        self.assertTrue(self.pairs()[1]['observed']>q['checks'][1])

    def test_never_open_after_the_start_slot_or_from_an_unsettled_or_blocked_solution(self):
        for reason in ('late','busy','range','budget','tactical','blocked','ray','stale','slot','unsettled','map','heading'):
            with self.subTest(reason=reason):
                self.setUp()
                if reason=='budget':self.a.max_shots=2
                if reason=='unsettled':self.a.last_input=100.815
                self.begin(err=7. if reason=='ray' else 0.,hold=reason=='tactical')
                if reason=='busy':self.a.candidate={'waiting':True}
                if reason=='range':self.rt.controller.observe_live_weapon_ranges=lambda *a:{'main_release_blocked_by_range':True}
                if reason=='blocked':self.a.release_blockers['slot']='busy'
                if reason=='stale':self.packet['capture_id']='other'
                if reason=='slot':self.rt.mode='wide_reload'
                if reason=='map':self.a.core.clear=False
                if reason=='heading':self.a.last_helm_completed=100.83
                self.serve(100.867 if reason=='late' else 100.842)
                self.assertEqual(self.a.reserved_events,0)
                self.assertFalse(self.pairs())

    def test_full_geometry_rechecked_and_normal_pair_reserved_for_each_catalogue_hull(self):
        for pid in PORT_SHIPS:
            with self.subTest(ship=pid):
                self.setUp(pid)
                self.begin(param=pid,period=2.2572)
                self.serve(100.844)
                self.assertEqual(len(self.pairs()[0]['ids']),gun_count(pid))
                self.assertTrue(all(self.pairs()[0]['review'].values()))
                self.assertFalse(self.a.shots)

    def test_slow_and_ordinary_are_unchanged(self):
        for seconds in (5.1,6.468,27.):
            self.setUp()
            self.begin(period=seconds)
            self.serve(100.845)
            self.assertFalse(self.pairs())
            self.assertIsNone(self.series.reading)
        self.setUp()
        self.a.reload_coverage=None
        self.begin()
        self.assertIsNone(self.series.reading)
        self.assertFalse(self.f.reserved)

    def test_earlier_in_pair_camera_is_only_usable_by_the_same_active_burst(self):
        self.begin()
        self.serve(100.844)
        q=self.pairs()[0]
        c=self.series
        edge=self.a._edge
        self.assertTrue(c.allows_sample(edge,c.burst.policy,None,6,100.864))
        for bad in (None,(),('prior',)):
            self.assertFalse(c.allows_sample(edge,bad,None,6,100.864))
        self.assertFalse(c.allows_sample(edge,c.burst.policy,None,6,q['checks'][0]))
        self.assertFalse(c.allows_sample(edge,c.burst.policy,None,5,100.864))
        self.assertFalse(c.allows_sample(edge,c.burst.policy,4,6,100.864))
        self.feed(100.864,6)
        self.serve(100.904)
        self.assertEqual(len(self.pairs()),2)

    def test_too_late_for_durable_reservation_keeps_allowance(self):
        self.begin()
        self.serve(100.861)
        self.assertFalse(self.f.reserved)
        self.assertEqual(self.a.reserved_events,0)

    def test_ordinary_pair_and_advance_cannot_claim_the_same_early_slot(self):
        self.begin()
        a=self.a
        a.shots.append({'input_inserted':True,'input_game_clock':100.847})
        self.assertFalse(self.series.prepare_early(a,a._edge))

    def test_due_pair_already_valid_at_source_rollover_does_not_wait(self):
        # Private withdrawal, projection 339. The old plan waited until
        # -8.33 ms even though all checks passed at -21.05 ms. The next
        # source frame superseded the timer at -12.26 ms.
        from unittest.mock import patch
        original = fixtures.reading
        now = 101. - .021046503
        def timed_frame(*args, **kwargs):
            frame, ui, reload = original(*args, **kwargs)
            frame.update(game_clock=now-.5064874, probe_sampling={'interval_game_seconds': .5})
            return frame, ui, reload

        self.a._first_down_delays.append(.0063286)
        self.begin()
        self.feed(100.883,6)
        self.feed(100.931,7)
        with patch.object(fixtures, 'reading', timed_frame):
            self.feed(now,8,err=2.074)
        self.assertIsNotNone(self.a.candidate)
        self.assertIsNone(self.a._staged)
        self.assertFalse(self.f.reserved)
        shot = self.f.fire()
        self.assertAlmostEqual(shot['input_game_clock'], now)
        self.assertGreater(shot['last_input_game_clock'], 101.)
        self.assertEqual(len(self.f.reserved), 1)
        self.assertFalse(self.a.poll_trigger(('s',1,7),9,100.987743,superseded=True))

    def test_rollover_is_only_a_scheduling_hint(self):
        self.begin()
        self.feed(100.883,6)
        self.feed(100.931,7)
        edge = self.a._edge
        plan = 100.992
        near = dict(game_clock=100.48,probe_sampling={'interval_game_seconds':.5})
        for invalid in ({}, dict(near,game_clock=100.5), dict(near,game_clock=float('nan')),
                        dict(near,probe_sampling=None), dict(near,probe_sampling=123),
                        dict(near,probe_sampling={'interval_game_seconds':False})):
            self.assertEqual(self.series.terminal_time(edge,100.979,plan,invalid),plan)
        self.assertEqual(self.series.terminal_time(edge,100.979,plan,near),100.979)
        self.assertEqual(self.series.terminal_time(edge,100.945,plan,near),plan)
        self.assertIsNone(self.series.terminal_time(edge,100.979,None,near))

    def test_absolute_slot_does_not_accumulate_one_late_press(self):
        self.begin()
        self.serve(100.854)
        x=self.pairs()[0]
        self.assertAlmostEqual(x['checks'][0],100.854)
        self.assertAlmostEqual(x['checks'][1],100.880)
        self.assertFalse(PairWindow.at(101.,1).can_begin(100.93))
        with self.assertRaises(ValueError):PairWindow.at(101.,2)
