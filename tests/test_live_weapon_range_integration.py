"""Real range decoder into tactical packets and foreground-only release gates."""
import copy
from dataclasses import replace
import json
from pathlib import Path
import shutil
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock,patch

from tests import test_own_weapon_ranges as ranges
from tests import test_combat_loop
from tests.test_windows_input import Clock,FakeBackend
from wows_autopilot.combat_loop import CombatLoop
from wows_autopilot.control_rollout import Controls,MotionState
from wows_autopilot.foundation_replay_bridge import FoundationReplayBridge
from wows_autopilot.main_weapon_executor import MainWeaponExecutor
from wows_autopilot.windows_input import BoundedInput

ROOT=Path(__file__).resolve().parents[1]


class LiveWeaponRangeIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):ranges.OwnRangeDecoderTests.setUpClass()

    def fixture(self,enabled=True):
        world,frame=ranges.OwnRangeDecoderTests().fixture()
        clock=Clock();actor=MainWeaponExecutor(NS(max_engagement_range_km=16.),clock=lambda:clock.now)
        controller=CombatLoop.__new__(CombatLoop)
        controller.use_live_weapon_ranges=enabled;controller.main_executor=actor
        controller.support=NS(secondary_range=12.5)
        controller.live_weapon_range_observation=None;controller._live_weapon_range_source=None
        return controller,world,frame,actor

    def test_foreground_changes_only_main_proof_and_cap_never_worker_support(self):
        c,w,f,actor=self.fixture()
        report=c.observe_live_weapon_ranges(w,f,100.)
        self.assertEqual(actor.core.max_engagement_range_km,19.806)
        self.assertEqual(c.support.secondary_range,12.5)
        self.assertEqual(report['release_expires_at'],100.75)
        self.assertFalse(report['main_release_blocked_by_range'])
        self.assertNotIn('weapon_ranges',actor.release_blockers)
        self.assertEqual(w.game_clock,100.);self.assertEqual(f['game_clock'],100.)

    def test_missing_or_expired_proof_blocks_release_without_reusing_old_permission(self):
        for problem in ('missing','expired'):
            c,w,f,actor=self.fixture();c.observe_live_weapon_ranges(w,f,100.)
            if problem=='missing':f['own_ship'].pop('weapon_ranges')
            report=c.observe_live_weapon_ranges(w,f,100.8 if problem=='expired' else 100.)
            self.assertTrue(report['main_release_blocked_by_range'])
            self.assertEqual(actor.core.max_engagement_range_km,19.806)
            backend=FakeBackend();clock=Clock();io=BoundedInput(backend,lambda:clock.now,clock.sleep)
            with self.assertRaisesRegex(ValueError,'release blocked'):
                actor.commit(io,lambda _:self.fail('unknown range reserved a shot'))
            self.assertEqual(backend.events,[])

    def test_range_shrink_revokes_old_candidate_and_updates_core_limit(self):
        c,w,f,actor=self.fixture();c.observe_live_weapon_ranges(w,f,100.)
        actor.pending={'lead':{'old':True}};actor.candidate={'old':True}
        row=f['own_ship']['weapon_ranges']['rows'][0]
        row.update(current_value=17.,circle_radius=17./.03*.002)
        c.observe_live_weapon_ranges(w,f,100.)
        self.assertEqual(actor.core.max_engagement_range_km,17.)
        self.assertIsNone(actor.pending);self.assertIsNone(actor.candidate)

    def test_training_default_retains_16km_policy_despite_longer_observed_range(self):
        c,w,f,actor=self.fixture(enabled=False)
        self.assertIsNone(c.observe_live_weapon_ranges(w,f,100.))
        self.assertEqual(actor.core.max_engagement_range_km,16.)
        self.assertEqual(c.support.secondary_range,12.5)

    def test_only_worker_prepare_updates_secondary_range_and_missing_proof_holds_it(self):
        base=test_combat_loop.CombatLoopTests();base.setUp();c=base.c;c.use_live_weapon_ranges=True
        for range_km,expected in ((9.2,9.2),(None,0.)):
            base.f['sequence']+=1;base.f['game_clock']+=.5
            with patch('wows_autopilot.combat_loop.decode_own_weapon_ranges',return_value={'secondary_range_km':range_km}):
                decision=c.prepare(base.f,0,base.now)
            self.assertEqual(c.support.secondary_range,expected)
            self.assertEqual(decision['live_weapon_ranges']['secondary_range_km'],range_km)

    def test_refresh_main_freezes_range_expiry_inside_existing_final_release_deadline(self):
        c,w,f,actor=self.fixture();actor.observe_frame=Mock();actor.observe=Mock();actor.synchronize=Mock(return_value=None)
        c._require_foundation_execution=Mock(return_value=None);c.observe_ammunition=Mock(return_value=None)
        c.decision_provider=None
        c.weapons=NS(ui_schema=json.loads((ROOT/'assets/ui/13699633/weapon-ui-schema.json').read_text()),
            prepare=Mock(return_value={'main_preparation':{'state':'structured_aim_ready'}}))
        target=next(s for s in w.ships if not s.own)
        decision={'state':'engage','world':w,'weapon_preparation':{'view_task':{'weapon':'main','target_id':target.entity_id},
            'orders':[{'weapon':'main','target_id':target.entity_id,'expires_at':102.,'ammo_id':4171219760}]}}
        current=c.refresh_main(decision,w,f,{'projection_tick':1},100.,anchor_game=100.,anchor_monotonic=0.,allow_final=True)
        self.assertEqual(actor.observe.call_args.kwargs['release_deadline_game_clock'],100.75)
        self.assertEqual(current['live_weapon_ranges']['main_range_km'],19.806)

    def test_worker_rejects_height_contradiction_before_overwriting_dimensions(self):
        base=test_combat_loop.CombatLoopTests();base.setUp();c=base.c
        world=c.builder.build(base.f,base.now)
        c.builder=NS(build=lambda *args:replace(world,map_width_km=36.,map_height_km=48.))
        with self.assertRaisesRegex(ValueError,'height contradicts'):c.prepare(base.f,0,base.now)

    @unittest.skipUnless(shutil.which('node'),'Node runtime required')
    def test_real_node_packet_uses_live_ranges_then_labels_last_known_planning_only(self):
        _,world,frame,_=self.fixture()
        world=replace(world,map_width_km=36.,map_height_km=36.)
        bridge=FoundationReplayBridge(ROOT,use_live_weapon_ranges=True);self.addCleanup(bridge.close)
        packets=[];original=bridge.worker.request
        def request(packet):packets.append(copy.deepcopy(packet));return original(packet)
        bridge.worker.request=request
        motion=MotionState(18.,18.,0.,0.,0.,0.,0.)
        result=bridge.observe(world,frame,motion,Controls(0,0),{},(18.,18.),None)
        self.assertEqual(packets[-1]['mainRangeKm'],19.806)
        self.assertEqual(packets[-1]['secondaryRangeKm'],12.5)
        self.assertTrue(result['proposal']['diagnostics']['ownWeaponRanges']['mainKnown'])
        frame=copy.deepcopy(frame);frame.update(sequence=8,game_clock=100.5);frame['own_ship'].pop('weapon_ranges')
        world=replace(world,sequence=8,game_clock=100.5)
        missing=bridge.observe(world,frame,motion,Controls(0,0),{},(18.,18.),None)
        self.assertEqual(packets[-1]['mainRangeKm'],19.806)
        proof=missing['proposal']['diagnostics']['ownWeaponRanges']
        self.assertFalse(proof['mainKnown']);self.assertEqual(proof['roles']['main'],'last_observed_planning_only')
        self.assertFalse(missing['proposal']['weaponReleaseAuthorized'])


if __name__=='__main__':unittest.main()
