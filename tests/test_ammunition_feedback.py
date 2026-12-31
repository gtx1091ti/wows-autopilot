"""Semantic ammo requests on synthetic variants of archived real UI frames.

No input backend is instantiated and these tests do not verify live key binds.
"""
import copy
import json
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from wows_autopilot.ammunition_feedback import AmmunitionFeedback
from wows_autopilot.world_state import WorldBuilder

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT/'evidence/telemetry/trials/moving-aim-20261204T122043193916Z/frames.jsonl'


class AmmunitionFeedbackTests(unittest.TestCase):
    def setUp(self):
        with SOURCE.open(encoding='utf-8') as stream:
            self.frame = json.loads(next(stream))
        self.schema = json.loads((ROOT/'assets/ui/13699633/weapon-ui-schema.json').read_text(encoding='utf-8'))
        self.ap = self.frame['own_ship']['fire_control']['selected_ammo_ids']['main']
        self.he = 99123  # Deliberately synthetic, not a live shell binding.
        self.keymap = {'source': 'explicit offline test keymap, not checked in client', 'build': '13699633',
            'ship_parameter_id': 4074714928, 'native_verified': False,
            'bindings': {'AP': {'key': '2', 'presses': 2, 'semantics': 'force_reload'},
                         'HE': {'key': '1', 'presses': 2, 'semantics': 'force_reload'}},
            'ammo_ids': {'AP': self.ap, 'HE': self.he}}
        self.feedback = AmmunitionFeedback(self.keymap, ui_schema=self.schema)
        self.clock = self.frame['game_clock']
        self.set_guns(1)
        self.world = self.build()
        self.target = next(s.entity_id for s in self.world.ships if not s.own and s.alive)

    def build(self):
        return WorldBuilder().build(self.frame, datetime.fromisoformat(self.frame['utc']).replace(tzinfo=timezone.utc))

    def set_guns(self, state, indices=None):
        for row in self.frame['components']['global']['gun']:
            if row['data'].get('type') == 0 and (indices is None or row['data'].get('index') in indices):
                row['data']['state'] = state

    def advance(self, dt=.5, ammo=None, state=None):
        self.frame['sequence'] += 1
        self.frame['game_clock'] += dt
        self.clock = self.frame['game_clock']
        if ammo:
            selected = self.he if ammo == 'HE' else self.ap
            fire = self.frame['own_ship']['fire_control']
            fire['selected_ammo_ids']['main'] = selected
            fire['ammo_parameters']['main'].update(id=selected, ammoType=ammo)
        if state is not None:
            self.set_guns(state)
        self.world = self.build()
        return self.feedback.observe(self.world, self.frame, self.clock)

    def lease(self, target=None):
        return {'context': self.world.source_session+'/'+str(self.world.battle_serial),
                'source_frame': self.world.sequence, 'target_id': self.target if target is None else target,
                'issued_at': self.clock, 'expires_at': self.clock+1.5}

    def propose(self, desired='HE', lease=None):
        return self.feedback.propose(self.world, self.frame, self.clock, desired, lease or self.lease())

    def submit(self):
        action = self.propose()
        result = self.feedback.submitted(action, self.world, self.frame, self.clock)
        return action, result

    def test_archived_ammo_binding_is_observed_and_never_authorizes_input(self):
        status = self.feedback.observe(self.world, self.frame, self.clock)
        self.assertEqual(status['observed_ammo'], 'AP')
        self.assertEqual(status['observed_ammo_id'], self.ap)
        self.assertFalse(status['reload_validation_required'])
        self.assertFalse(status['weapon_release_authorized'])
        self.assertFalse(status['native_input_authorized'])

    def test_no_keymap_means_no_request_and_no_guessed_defaults(self):
        f = AmmunitionFeedback()
        self.assertIsNone(f.propose(self.world, self.frame, self.clock, 'HE', self.lease()))
        self.assertEqual(f.status()['reason'], 'keymap_not_declared')
        malformed = copy.deepcopy(self.keymap)
        malformed['bindings']['HE'].pop('presses')
        with self.assertRaisesRegex(ValueError, 'explicit ammunition key presses'):
            AmmunitionFeedback(malformed)

    def test_declared_action_preserves_target_and_requires_acknowledgments(self):
        action = self.propose()
        self.assertEqual((action['key'], action['presses'], action['input_semantics']), ('1', 2, 'force_reload'))
        self.assertEqual(action['target_id'], self.target)
        self.assertTrue(action['invalidate_main_final'])
        self.assertTrue(action['requires_reload_ui_revalidation'])
        self.assertFalse(action['keymap_native_verified'])
        self.assertFalse(action['native_input_authorized'])
        self.assertEqual(action, self.propose())  # Preparing twice is not a second attempt.

    def test_submission_is_not_observation_or_reload_completion(self):
        action, result = self.submit()
        self.assertTrue(result['invalidate_main_final'])
        status = self.feedback.status()
        self.assertEqual(status['observed_ammo'], 'AP')
        self.assertEqual(status['pending']['request_id'], action['request_id'])
        self.assertTrue(status['reload_validation_required'])
        with self.assertRaisesRegex(ValueError, 'pending'):
            self.feedback.submitted(action, self.world, self.frame, self.clock)

    def test_target_and_desired_changes_do_not_replace_pending_request(self):
        action, _ = self.submit()
        self.advance()
        other = next(s.entity_id for s in self.world.ships if not s.own and s.entity_id != self.target)
        self.assertIsNone(self.propose('AP', self.lease(other)))
        self.assertIsNone(self.propose('HE', self.lease(other)))
        self.assertEqual(self.feedback.pending['target_id'], action['target_id'])
        self.assertEqual(self.feedback.pending['request_id'], action['request_id'])

    def test_selection_ack_requires_new_frame_and_does_not_clear_reload_requirement(self):
        self.submit()
        unchanged = self.feedback.observe(self.world, self.frame, self.clock+.1)
        self.assertFalse(unchanged['events'])
        result = self.advance(ammo='HE', state=4)
        self.assertTrue(any(e['kind'] == 'ammunition_selection_acknowledged' for e in result['events']))
        self.assertIsNone(result['pending'])
        self.assertTrue(result['reload_validation_required'])
        self.advance(state=1)
        self.assertTrue(self.feedback.status()['reload_validation_required'])  # Explicit external acceptance still required.
        event = self.feedback.acknowledge_reload_validation(self.world, self.frame, self.clock, ammo_id=self.he)
        self.assertFalse(self.feedback.status()['reload_validation_required'])
        self.assertFalse(event['weapon_release_authorized'])
        self.assertEqual(set(event['ui_mount_ids']), {0, 256, 512, 768})

    def test_selected_he_with_unchanged_ready_guns_cannot_claim_new_ammo_loaded(self):
        self.submit()
        self.advance(ammo='HE', state=1)
        with self.assertRaisesRegex(ValueError, 'reload-to-ready evidence incomplete'):
            self.feedback.acknowledge_reload_validation(self.world, self.frame, self.clock, ammo_id=self.he)
        self.assertTrue(self.feedback.status()['reload_validation_required'])
        self.assertIsNone(self.propose('AP'))

    def test_every_remaining_mount_needs_post_change_reload_then_ready(self):
        self.submit()
        self.advance(ammo='HE')
        self.set_guns(3, [0, 1, 2])
        self.advance()
        self.advance(state=1)
        with self.assertRaisesRegex(ValueError, 'reload-to-ready'):
            self.feedback.acknowledge_reload_validation(self.world, self.frame, self.clock, ammo_id=self.he)
        self.set_guns(3, [3]); self.advance(); self.advance(state=1)
        self.feedback.acknowledge_reload_validation(self.world, self.frame, self.clock, ammo_id=self.he)
        self.assertFalse(self.feedback.status()['reload_validation_required'])

    def test_reload_validation_cannot_reuse_pre_request_reload_or_other_ammo(self):
        self.set_guns(3); self.world = self.build()
        self.feedback.observe(self.world, self.frame, self.clock)
        self.submit(); self.advance(ammo='HE', state=1)
        with self.assertRaisesRegex(ValueError, 'identity mismatch'):
            self.feedback.acknowledge_reload_validation(self.world, self.frame, self.clock, ammo_id=self.ap)
        with self.assertRaisesRegex(ValueError, 'reload-to-ready'):
            self.feedback.acknowledge_reload_validation(self.world, self.frame, self.clock, ammo_id=self.he)

    def test_continuing_an_old_reload_is_not_a_new_ammo_reload_transition(self):
        self.set_guns(3); self.world = self.build()
        self.submit()
        self.advance(ammo='HE', state=3)
        self.advance(state=1)
        with self.assertRaisesRegex(ValueError, 'reload-to-ready'):
            self.feedback.acknowledge_reload_validation(self.world, self.frame, self.clock, ammo_id=self.he)
        self.assertTrue(self.feedback.status()['reload_validation_required'])

    def test_timeout_is_single_terminal_failure_without_automatic_retries(self):
        self.submit()
        result = self.advance(dt=3.1)
        self.assertEqual(result['blocked_reason'], 'selection_ack_timeout')
        self.assertEqual(sum(e['kind'] == 'ammunition_request_failed' for e in result['events']), 1)
        for _ in range(8):
            self.assertIsNone(self.propose())
            self.assertFalse(self.advance()['events'])
        self.assertTrue(self.feedback.status()['reload_validation_required'])

    def test_confirmed_sap_modes_do_not_require_an_artificial_reload(self):
        # 063128394735Z frames 260/261: all 16 mounts stayed READY after F.
        from wows_autopilot.ship_identity import BARBIANO
        own = self.frame['own_ship']
        own['parameter_binding']['parameter_id'] = BARBIANO
        for ship in self.frame['visible_ships']:
            if ship['uiId']==own['uiId']:
                ship['parameter_binding']['parameter_id'] = BARBIANO
        self.feedback = AmmunitionFeedback(ui_schema=self.schema)
        fc = own['fire_control']
        def sample(ammo, state=1):
            fc['selected_ammo_ids']['main'] = ammo
            fc['ammo_parameters']['main'] = dict(id=ammo, ammoType='CS', bulletSpeed=860.,
                bulletAirDrag=.2614, bulletDiametr=.09, bulletMass=10.1)
            return self.advance(state=state)
        for ammo, state in ((4193239792,1),(4192191216,1),(4193239792,3),(4192191216,1)):
            result = sample(ammo,state)
            self.assertEqual(result['observed_ammo_id'],ammo)
            self.assertFalse(result['reload_validation_required'])
            if result['events']:
                self.assertTrue(result['invalidate_main_final'])
        with patch('wows_autopilot.ammunition_feedback.shell_type',return_value='CS'):
            self.assertTrue(sample(99123)['reload_validation_required'])

    def test_passive_cs_requires_bound_shell_and_does_not_gain_an_ammo_key(self):
        self.frame['own_ship']['fire_control']['ammo_parameters']['main']['ammoType']='CS'
        # Merely relabelling the AP round in a snapshot is insufficient.
        passive=AmmunitionFeedback(ui_schema=self.schema)
        self.assertIsNone(passive.observe(self.world,self.frame,self.clock)['observed_ammo'])
        with patch('wows_autopilot.ammunition_feedback.shell_type',return_value='CS') as resolve:
            passive=AmmunitionFeedback(ui_schema=self.schema)
            result=passive.observe(self.world,self.frame,self.clock)
            resolve.assert_called_once_with(self.keymap['ship_parameter_id'],self.ap)
            self.assertEqual(result['observed_ammo'],'CS')
            self.assertIsNone(passive.propose(self.world,self.frame,self.clock,'CS',self.lease()))
            self.assertIsNone(self.feedback.observe(self.world,self.frame,self.clock)['observed_ammo'])
            self.frame['game_version']='other'
            self.assertIsNone(AmmunitionFeedback().observe(self.world,self.frame,self.clock)['observed_ammo'])

    def test_unknown_selection_or_inconsistent_id_never_produces_key(self):
        self.feedback.observe(self.world, self.frame, self.clock)
        self.frame['sequence'] += 1; self.frame['game_clock'] += .5; self.clock += .5
        self.frame['own_ship']['fire_control']['ammo_parameters']['main']['id'] = self.he
        self.world = self.build()
        self.assertIsNone(self.propose())
        self.assertIsNone(self.feedback.status()['observed_ammo'])
        self.assertEqual(self.feedback.status()['last_known_ammo'], 'AP')

    def test_none_unknown_and_ineligible_targets_do_not_produce_actions(self):
        for desired in (None, 'SAP', 'torpedo'):
            self.assertIsNone(self.propose(desired))
        for target in (None, self.world.own_id, 99999999):
            lease = self.lease(); lease['target_id'] = target
            self.assertIsNone(self.propose('HE', lease))
        lease = self.lease(); lease['context'] = 'another/1'
        self.assertIsNone(self.propose('HE', lease))
        lease = self.lease(); lease['source_frame'] -= 1
        self.assertIsNone(self.propose('HE', lease))

    def test_stale_lease_and_stale_frame_do_not_get_submitted(self):
        action = self.propose()
        with self.assertRaisesRegex(ValueError, 'stale'):
            self.feedback.submitted(action, self.world, self.frame, self.clock+1.)
        expired = self.lease(); expired['expires_at'] = self.clock
        self.assertIsNone(self.propose('HE', expired))
        future = self.lease(); future['issued_at'] = self.clock+.1
        self.assertIsNone(self.propose('HE', future))
        with self.assertRaisesRegex(ValueError, 'wall-clock'):
            self.feedback.observe(replace(self.world, age_seconds=1), self.frame, self.clock)

    def test_cancelled_preparation_and_tampered_action_cannot_be_reused(self):
        action = self.propose()
        tampered = copy.deepcopy(action); tampered['key'] = '9'
        with self.assertRaisesRegex(ValueError, 'current prepared request'):
            self.feedback.submitted(tampered, self.world, self.frame, self.clock)
        self.assertIsNone(self.propose(None))
        with self.assertRaisesRegex(ValueError, 'current prepared request'):
            self.feedback.submitted(action, self.world, self.frame, self.clock)

    def test_context_change_cancels_pending_and_old_context_cannot_return(self):
        self.submit(); old = copy.deepcopy(self.frame)
        self.frame['session'] += '/next'; self.frame['battle_serial'] += 1
        self.world = self.build()
        result = self.feedback.observe(self.world, self.frame, self.clock)
        self.assertIsNone(result['pending']); self.assertFalse(result['reload_validation_required'])
        self.assertTrue(any(e['kind'] == 'ammunition_request_context_cancelled' for e in result['events']))
        self.frame = old; self.world = self.build()
        with self.assertRaisesRegex(ValueError, 'retired battle'):
            self.feedback.observe(self.world, self.frame, self.clock)

    def test_manual_ammo_change_invalidates_main_final_and_stays_unverified(self):
        self.feedback.observe(self.world, self.frame, self.clock)
        result = self.advance(ammo='HE', state=4)
        first_token = result['reload_validation_requirement']['token']
        self.assertTrue(result['invalidate_main_final'])
        self.assertTrue(result['reload_validation_required'])
        result = self.advance(ammo='AP', state=4)
        self.assertNotEqual(result['reload_validation_requirement']['token'], first_token)
        self.assertEqual(result['reload_validation_requirement']['expected_ammo'], 'AP')

    def test_same_frame_changes_and_backwards_sequence_are_rejected(self):
        self.feedback.observe(self.world, self.frame, self.clock)
        original = copy.deepcopy(self.frame)
        self.frame['own_ship']['fire_control']['selected_ammo_ids']['main'] = self.he
        self.frame['own_ship']['fire_control']['ammo_parameters']['main'].update(id=self.he, ammoType='HE')
        with self.assertRaisesRegex(ValueError, 'same observation frame'):
            self.feedback.observe(self.build(), self.frame, self.clock)
        self.frame = copy.deepcopy(original); self.advance()
        self.frame = original
        with self.assertRaisesRegex(ValueError, 'moved backwards'):
            self.feedback.observe(self.build(), self.frame, self.frame['game_clock'])

    def test_unverified_keymap_cannot_gain_authority_from_selection_or_ui_ack(self):
        self.submit(); self.advance(ammo='HE', state=3); self.advance(state=1)
        result = self.feedback.acknowledge_reload_validation(self.world, self.frame, self.clock, ammo_id=self.he)
        self.assertFalse(result['native_input_authorized'])
        self.assertFalse(self.feedback.status()['keymap_native_verified'])

    def test_without_versioned_ui_schema_requirement_remains_opaque(self):
        self.feedback = AmmunitionFeedback(self.keymap)
        self.submit(); self.advance(ammo='HE', state=3); self.advance(state=1)
        with self.assertRaisesRegex(ValueError, 'versioned main UI schema'):
            self.feedback.acknowledge_reload_validation(self.world, self.frame, self.clock, ammo_id=self.he)
        self.assertTrue(self.feedback.status()['reload_validation_required'])

    def test_keymap_build_ship_and_own_identity_are_bound(self):
        for key, value in (('build', 'other'), ('ship_parameter_id', 7)):
            keymap = copy.deepcopy(self.keymap); keymap[key] = value
            with self.assertRaisesRegex(ValueError, 'keymap build or ship'):
                AmmunitionFeedback(keymap).observe(self.world, self.frame, self.clock)
        raw = copy.deepcopy(self.frame); raw['own_ship']['uiId'] += 1
        with self.assertRaisesRegex(ValueError, 'own ship binding'):
            self.feedback.observe(self.world, raw, self.clock)


if __name__ == '__main__':
    unittest.main()
