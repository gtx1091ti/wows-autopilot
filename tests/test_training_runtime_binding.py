"""Integration boundaries for strategy-controlled training; no native backend."""
import json
from pathlib import Path
from types import SimpleNamespace as NS
import unittest

from tests import test_combat_loop as loop_fixtures
from tests import test_training_execution as training_fixtures
from wows_autopilot.combat_loop import CombatLoop
from wows_autopilot.combat_runtime import CombatRuntime

ROOT = Path(__file__).resolve().parents[1]


class TrainingRuntimeBindingTests(unittest.TestCase):
    def controller(self, gate):
        base = loop_fixtures.CombatLoopTests()
        base.setUp()
        old = base.c
        controller = CombatLoop(old.profile, old.arena, ROOT / 'assets/parameters/13699633',
            old.binding, old.blocked, verify_loadout=False, decision_provider=object(), training_gate=gate)
        controller.main_executor = NS(core=NS(prepare=lambda *a, **k: {'projection_decision': None, 'state': 'waiting'}),
            context=None, moving=False, pending=None, candidate=None, shots=[], max_shots=0,
            pause_for_order_refresh=lambda: None,interrupt=lambda *a: None, synchronize=lambda *a: None, stop=lambda: None,
            tick=lambda io, now: io.aim_step(8, 0), drain_events=lambda: [])
        controller.weapons = NS(main_lock_decoder=NS(observe=lambda _: None))
        return controller

    def fixture(self, **kwargs):
        f = training_fixtures.TrainingExecutionTests().fixture(allowed_actions=('camera',), fire_modes=(),
            max_navigation_inputs=0, max_fire_events=0, max_clicks=0, **kwargs)
        f.world.ships[1].screen_xy = None
        f.frame['components']['global']['camera'] = [{'data': {'isBinocular': False, 'isAnimating': False}}]
        f.decision.update(state='engage', world=f.world, offline_only=True, prepared_at=50.)
        f.controller = self.controller(f.gate)
        # This fixture supplies a mock world/plan and no kinematic measurements.
        f.controller.motion=NS(sample=lambda world:None)
        f.acquisition_calls = []
        f.acquisition = NS(trajectory=NS(key=None,halt=lambda:None), events=[], reset=lambda: None, bind=lambda *a: None,
            tick=lambda io, now: (f.acquisition_calls.append(now), io.aim_step(12, 0)),
            decision=lambda *a: None, observe=lambda *a: None)
        return f

    def runtime(self, f):
        runtime = CombatRuntime(f.controller, f.acquisition, 'capture-1', lambda _: None, lambda _: None,
                                clock=lambda: f.clock.now)
        runtime.worker.close()
        pending = [f.decision]
        runtime.worker = NS(future=None, poll=lambda: pending.pop(0) if pending else None,
                            submit=lambda *a: False, close=lambda: None)
        runtime.builder = NS(build=lambda *a: f.world)
        return runtime

    def test_recovery_discards_gate_lease_and_rejects_the_inflight_result(self):
        f=self.fixture()
        rt=self.runtime(f)
        try:
            f.gate.observe(f.world,f.frame,f.world.game_clock,f.clock.now)
            f.gate.accept(f.decision)
            rt.world=f.world;rt.decision=f.decision
            self.assertTrue(f.gate.current(f.decision))
            rt.recover_from_error(f.io,ValueError('offline injected failure'))
            self.assertFalse(f.gate.current(f.decision))
            rt.step(f.frame,None,f.io)
            self.assertIsNone(rt.decision)
            self.assertEqual(rt.discarded_decisions,1)
            self.assertFalse(f.gate.current(f.decision))
        finally:rt.worker.close()

    def test_acquisition_cannot_receive_raw_input_even_when_lease_is_valid(self):
        f = self.fixture()
        runtime = self.runtime(f)
        try:
            with self.assertRaisesRegex(ValueError, 'scoped training input'):
                runtime.step(f.frame, None, f.raw)
            self.assertEqual(f.backend.events, [])
            self.assertEqual(f.acquisition_calls, [])
        finally:
            runtime.close(f.io)

    def test_runtime_rejects_other_gate_wrapper_and_detached_gate(self):
        for detach in (False, True):
            with self.subTest(detach=detach):
                f, other = self.fixture(), self.fixture()
                runtime = self.runtime(f)
                if detach:
                    f.controller.training_gate = None
                try:
                    with self.assertRaisesRegex(ValueError, 'original scoped'):
                        runtime.step(f.frame, None, f.io if detach else other.io)
                    self.assertEqual(f.backend.events, [])
                    self.assertEqual(other.backend.events, [])
                finally:
                    runtime.close(f.io)

    def test_real_runtime_acquisition_uses_current_scoped_owner(self):
        f = self.fixture()
        runtime = self.runtime(f)
        try:
            runtime.step(f.frame, None, f.io)
            self.assertEqual(f.acquisition_calls, [50.])
            self.assertTrue(f.backend.events)
            self.assertTrue(all(e[0] == 'move_relative' for e in f.backend.events))
            self.assertEqual(f.scope.budget['reserved']['physical_clicks'], 0)
        finally:
            runtime.close(f.io)

    def test_runtime_null_fire_target_holds_camera_without_legacy_fallback(self):
        f = self.fixture(target=None)
        runtime = self.runtime(f)
        try:
            runtime.step(f.frame, None, f.io)
            self.assertEqual(runtime.accepted_decisions, 1)
            self.assertEqual(f.acquisition_calls, [])
            self.assertEqual(f.backend.events, [])
        finally:
            runtime.close(f.io)

    def test_stale_source_blocks_acquisition_before_proposal_expires(self):
        f = self.fixture()
        runtime = self.runtime(f)
        try:
            runtime.step(f.frame, None, f.io)
            before = list(f.backend.events)
            f.clock.now = 50.76
            self.assertTrue(f.gate.current())
            # feedback.md 33: a stale source sends no input and is recovered; the battle continues.
            runtime.step(f.frame, None, f.io)
            recovered=[e for e in runtime.drain_events() if e['kind']=='waiting_for_fresh_order']
            self.assertTrue(recovered and 'source expired' in recovered[-1]['reason'])
            self.assertTrue(runtime._waiting_for_new_lease)
            self.assertEqual(f.backend.events[:len(before)], before)
            self.assertFalse([e for e in f.backend.events[len(before):] if 'down' in str(e).lower() or 'move' in str(e).lower()])
        finally:
            runtime.close(f.io)

    def test_known_foreign_capture_cannot_continue_using_recent_cached_frame(self):
        f = self.fixture()
        runtime = self.runtime(f)
        try:
            runtime.step(f.frame, None, f.io)
            before = list(f.backend.events)
            foreign = dict(f.frame, probe_sampling={'capture_limits': {'id': 'another-capture'}})
            f.clock.now = 50.1  # Cached source is still otherwise fresh.
            with self.assertRaises(ValueError):
                runtime.step(foreign, None, f.io)
            self.assertEqual(f.backend.events, before)
        finally:
            runtime.close(f.io)

    def test_controller_detaching_provider_cannot_enable_raw_main_tick(self):
        f = self.fixture()
        f.controller.decision_provider = None
        with self.assertRaisesRegex(ValueError, 'input owner'):
            f.controller.tick_main(f.raw, 50.)
        self.assertEqual(f.backend.events, [])

    def test_controller_detaching_provider_and_gate_cannot_enable_raw_main_tick(self):
        f = self.fixture()
        f.controller.decision_provider = f.controller.training_gate = None
        with self.assertRaisesRegex(ValueError, 'bounded training scope'):
            f.controller.tick_main(f.raw, 50.)
        self.assertEqual(f.backend.events, [])

    def test_execute_cannot_downgrade_to_legacy_by_detaching_provider(self):
        f = self.fixture()
        f.controller.decision_provider = None
        previews = []
        f.controller.preview_execution = lambda *a, **k: (previews.append(True) or {'action': None})
        with self.assertRaises(ValueError):
            f.controller.execute({'offline_only': False}, f.raw, 50., allow_navigation=False)
        self.assertEqual(previews, [])
        self.assertEqual(f.backend.events, [])

    def test_accepted_camera_target_cannot_be_mutated_in_place(self):
        f = self.fixture()
        f.decision['focus_id'] = 21
        f.decision['weapon_preparation']['orders'][0]['target_id'] = 21
        f.decision['weapon_preparation']['view_task']['target_id'] = 21
        with self.assertRaises(ValueError):
            f.io.aim_step(20, 0)
        self.assertEqual(f.backend.events, [])

    def test_strategy_null_target_reaches_actual_planning_orders_as_hold(self):
        f = loop_fixtures.CombatLoopTests()
        f.setUp()
        schema = json.loads((ROOT / 'assets/ui/13699633/weapon-ui-schema.json').read_text(encoding='utf-8'))
        f.c.weapons = NS(ui_schema=schema)
        proposal = {'diagnostics': {'forecastPressure': 0.}, 'integrationVetoes': [],
                    'strategy': {'mode': 'transit'}, 'tactical': {'target': None}}
        f.c.decision_provider = NS(observe=lambda *a: {'focus_id': None, 'suggested_controls': {'telegraph': 0, 'rudder': 0},
                                                       'proposal': proposal})
        decision = f.c.prepare(f.f, 0., f.now, planning_only=True)
        main = next(o for o in decision['weapon_preparation']['orders'] if o['weapon'] == 'main')
        self.assertIsNone(decision['focus_id'])
        self.assertIsNone(main['target_id'])
        self.assertFalse(decision['weapon_preparation']['weapon_release_authorized'])


if __name__ == '__main__':
    unittest.main()
