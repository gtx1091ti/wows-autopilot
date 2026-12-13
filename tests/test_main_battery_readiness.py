"""Whole-battery readiness is explicit; a double click alone proves no salvo."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace as NS
import unittest

from tests import test_main_weapon_executor as fixtures
from wows_autopilot.main_weapon_executor import MainWeaponExecutor
from wows_autopilot.main_factory import load_main_pipeline
from wows_autopilot.weapon_ui import decode_main_ui

ROOT = Path(__file__).resolve().parents[1]
CAPTURE = ROOT / 'evidence/telemetry/trials/director-training-20261205T103222Z/director-frames.jsonl'


class MainBatteryReadinessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        frames = [json.loads(line) for line in CAPTURE.read_text(encoding='utf-8').splitlines()]
        cls.frames = {f['sequence']: f for f in frames}
        cls.schema = json.loads((ROOT / 'assets/ui/13699633/weapon-ui-schema.json').read_text(encoding='utf-8'))

    def fixture(self, minimum=4):
        f = fixtures.MainWeaponExecutorTests()
        f.setUp()
        f.actor = MainWeaponExecutor(f.core, max_shots=2, minimum_ready_guns=minimum, clock=lambda: f.clock.now)
        return f

    def full_ui(self):
        # Counterfactual readiness if we had waited instead of firing at 61:
        # real frame 62 supplies alignment; all four remain loaded without fire.
        ui = decode_main_ui(self.frames[62], self.schema)
        for g in ui['guns']:
            g.update(state_code=1, state_name='READY', reload_ready_from_ui=True, ui_fire_conditions_met=True)
        ui['ready_ui_gun_ids'] = ui['ui_ready_and_aimed_gun_ids'] = [0, 256, 512, 768]
        return ui

    def observe(self, f, sequence, ui):
        now = 100 + f.clock.now
        lead = f.actor.synchronize(('s', 1, 7), now) or {'context': ('s', 1), 'target_id': 7,
            'observed_at': now, 'flight_time_s': 5., 'final': False, 'aim_part': 'superstructure'}
        prepared = {'context': ('s', 1), 'target_id': 7, 'state': 'structured_aim_ready',
            'motion': {'history_span_s': 5., 'observed_at': now}, 'lead': lead, 'flight_time_game_s': 5.,
            'measurement': {'observed_game_clock': now, 'read_started_game_clock': now}, 'error_ui_pixels': (0., 0.)}
        f.world = NS(source_session='s', battle_serial=1, sequence=sequence, game_clock=now,
                     ships=[NS(entity_id=7, hp=1000.)])
        f.frame = {'session': 's', 'battle_serial': 1, 'sequence': sequence, 'ribbon_capture': {'registered': True, 'events': []}}
        return f.actor.observe(prepared, f.world, f.frame, ui, sequence, now,
            anchor_game=now, anchor_monotonic=f.clock.now)

    def candidate(self, f, ui=None):
        ui = ui or self.full_ui()
        f.clock.now = .2
        self.observe(f, 1, ui)
        f.clock.now = .4
        self.observe(f, 2, ui)
        self.assertIsNotNone(f.actor.candidate)

    def feedback(self, f, shot, ui, seq=3):
        f.world.sequence = f.frame['sequence'] = seq
        f.world.game_clock = shot['input_game_clock'] + .5 + (seq-3)*.5
        f.actor.observe_frame(f.world, f.frame, ui, f.world.game_clock)

    def test_count_is_explicit_positive_bounded_integer(self):
        for value in (0, 9, True, 1.5):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'minimum ready guns'):
                MainWeaponExecutor(NS(), minimum_ready_guns=value)

    def test_recorded_two_aimed_waits_until_next_full_ready_observation(self):
        f = self.fixture()
        prior = decode_main_ui(self.frames[61], self.schema)
        self.assertEqual(prior['ready_ui_gun_ids'], [0, 256, 512, 768])
        self.assertEqual(prior['ui_ready_and_aimed_gun_ids'], [512, 768])
        f.clock.now = .2
        self.observe(f, 1, prior)
        self.assertIsNone(f.actor.pending)
        self.assertIsNone(f.actor.candidate)
        f.clock.now = .7
        self.observe(f, 2, self.full_ui())
        self.assertIsNotNone(f.actor.pending)
        self.assertIsNone(f.actor.candidate)  # Final observation still required.
        f.clock.now = .9
        self.observe(f, 3, self.full_ui())
        self.assertEqual(f.actor.candidate['aimed_ready_guns'], [0, 256, 512, 768])
        self.assertEqual(f.backend.events, [])

    def test_duplicate_ids_cannot_satisfy_minimum(self):
        f = self.fixture()
        ui = self.full_ui()
        ui['ui_ready_and_aimed_gun_ids'] = [512, 768, 512, 768]
        f.clock.now = .2
        self.observe(f, 1, ui)
        self.assertIsNone(f.actor.pending)

    def test_alignment_loss_during_final_prevents_candidate(self):
        f = self.fixture()
        f.clock.now = .2
        self.observe(f, 1, self.full_ui())
        f.clock.now = .4
        self.observe(f, 2, decode_main_ui(self.frames[61], self.schema))
        self.assertIsNone(f.actor.candidate)
        self.assertIn('minimum_aimed_ready_guns', f.actor.waiting_reason)

    def test_default_one_allows_intentional_partial_battery_and_records_two_sets(self):
        f = self.fixture(minimum=1)
        self.candidate(f, decode_main_ui(self.frames[61], self.schema))
        shot = f.actor.commit(f.io, lambda _: None, fire_mode='salvo')
        self.assertEqual(shot['loaded_guns_before'], [0, 256, 512, 768])
        self.assertEqual(shot['aimed_ready_guns_before'], [512, 768])
        self.assertEqual(shot['ready_guns_before'], shot['loaded_guns_before'])
        self.assertFalse(shot['gun_count_verified_from_input'])
        self.feedback(f, shot, decode_main_ui(self.frames[62], self.schema))
        self.assertEqual(shot['reload_guns_observed'], [512, 768])
        self.assertTrue(shot['reload_transition_verified'])
        self.assertTrue(shot['all_expected_aimed_guns_entered_reload'])
        self.assertFalse(shot['all_loaded_guns_entered_reload'])

    def test_commit_rechecks_policy_and_aligned_set_before_reservation(self):
        for mutation in ('policy', 'ids'):
            with self.subTest(mutation=mutation):
                f = self.fixture()
                self.candidate(f)
                if mutation == 'policy':
                    f.actor.minimum_ready_guns = 1
                else:
                    f.actor.candidate['aimed_ready_guns'] = [512, 768]
                with self.assertRaises(ValueError):
                    f.actor.commit(f.io, lambda _: self.fail('must not reserve'))
                self.assertEqual(f.backend.events, [])

    def test_second_press_rechecks_frozen_set_and_retains_partial_receipt(self):
        f = self.fixture()
        self.candidate(f)
        candidate = f.actor.candidate
        original = f.backend.send
        def send(event, *args):
            original(event, *args)
            if event == 'mouse_down':
                candidate['aimed_ready_guns'] = [512, 768]
        f.backend.send = send
        shot = f.actor.commit(f.io, lambda _: None, fire_mode='salvo')
        self.assertTrue(shot['input_partial'])
        self.assertEqual(shot['input_progress']['mouse_downs_confirmed'], 1)
        self.assertIn('insufficient aimed', shot['input_deferral_reason'])
        self.assertFalse(f.actor.stopped);self.assertFalse(f.io.cancel.is_set())
        self.assertEqual(f.io.held, [])

    def test_missing_or_wrong_gun_state_does_not_claim_reload(self):
        for variant in ('missing', 'destroyed', 'aggregate_only'):
            with self.subTest(variant=variant):
                f = self.fixture()
                self.candidate(f)
                shot = f.actor.commit(f.io, lambda _: None)
                ui = self.full_ui()
                if variant == 'missing':
                    ui['guns'] = []
                elif variant == 'destroyed':
                    for gun in ui['guns']:
                        gun.update(state_code=8, state_name='DESTROYED')
                else:
                    ui = {'ready_ui_gun_ids': []}
                self.feedback(f, shot, ui)
                self.assertFalse(shot['reload_transition_observed'])
                self.assertFalse(shot['reload_transition_verified'])
                self.assertEqual(shot['reload_guns_observed'], [])

    def test_actual_all_mount_reload_edges_prove_expected_set_not_click_count(self):
        f = self.fixture()
        self.candidate(f)
        shot = f.actor.commit(f.io, lambda _: None, fire_mode='salvo')
        ui = self.full_ui()
        for gun in ui['guns']:
            gun.update(state_code=3, state_name='RELOAD')
        ui['ready_ui_gun_ids'] = ui['ui_ready_and_aimed_gun_ids'] = []
        self.feedback(f, shot, ui)
        self.assertTrue(shot['all_expected_aimed_guns_entered_reload'])
        self.assertTrue(shot['all_loaded_guns_entered_reload'])
        self.assertEqual(shot['reload_guns_observed'], [0, 256, 512, 768])
        self.assertFalse(shot['gun_count_verified_from_input'])

    def test_legacy_aggregate_disappearance_is_explicitly_unverified(self):
        f = fixtures.MainWeaponExecutorTests()
        f.setUp()
        f.candidate()
        shot = f.actor.commit(f.io, lambda _: None)
        self.feedback(f, shot, {'ready_ui_gun_ids': []})
        self.assertTrue(shot['reload_transition_observed'])
        self.assertTrue(shot['legacy_ready_set_change_unverified'])
        self.assertFalse(shot['reload_transition_verified'])
        self.assertFalse(shot['all_expected_aimed_guns_entered_reload'])

    def test_factory_passes_explicit_full_battery_requirement(self):
        _, actor, _ = load_main_pipeline(ROOT, minimum_ready_guns=4)
        self.assertEqual(actor.minimum_ready_guns, 4)


if __name__ == '__main__':
    unittest.main()
