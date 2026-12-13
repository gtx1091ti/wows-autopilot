"""Global main ownership survives coordination; all operations remain preparation."""
import unittest
from dataclasses import replace

from tests import test_main_fire_control, test_structured_main_aim
from wows_autopilot.weapon_orders import Target, Opportunity


class WeaponCoordinatorGlobalOwnerTests(unittest.TestCase):
    def legacy_fixture(self):
        fixture = test_main_fire_control.WeaponCoordinatorTests()
        fixture.setUp()
        # The nearby DD has no bounded independent processing guarantee.
        fixture.ops[0] = replace(fixture.ops[0], disable_time_upper_seconds=None)
        return fixture

    @staticmethod
    def orders(result):
        return {order['weapon']: order for order in result['orders']}

    def assert_passive(self, result):
        self.assertFalse(result['input_sent'])
        self.assertFalse(result['weapon_release_authorized'])
        self.assertTrue(all(not o['weapon_release_authorized'] for o in result['orders']))

    def test_global_main_and_secondary_share_battleship(self):
        f = self.legacy_fixture()
        result = f.prepare(main_target_override=8)
        orders = self.orders(result)
        self.assertEqual(orders['main']['target_id'], 8)
        self.assertEqual(result['main_preparation']['target_id'], 8)
        self.assertEqual(orders['secondary']['target_id'], 8)
        self.assertEqual(orders['torpedoes']['target_id'], 9)
        self.assertEqual(result['view_task']['target_id'], 8)
        self.assert_passive(result)

    def test_explicit_none_holds_main_while_secondary_remains_independent(self):
        result = self.legacy_fixture().prepare(main_target_override=None)
        orders = self.orders(result)
        self.assertIsNone(orders['main']['target_id'])
        self.assertEqual(orders['main']['action'], 'hold')
        self.assertEqual(orders['secondary']['target_id'], 7)
        self.assertIsNone(result['world_aim_request'])
        self.assert_passive(result)

    def test_omitted_override_preserves_legacy_urgent_assistance(self):
        result = self.legacy_fixture().prepare()
        self.assertEqual(self.orders(result)['main']['target_id'], 7)
        self.assertEqual(result['main_preparation']['target_id'], 7)
        self.assert_passive(result)

    def test_missing_dead_friendly_or_assessment_hidden_override_rejected(self):
        for scenario in ('missing', 'dead', 'friendly', 'hidden_assessment', 'unknown_id'):
            with self.subTest(scenario=scenario):
                f = self.legacy_fixture()
                own = next(s for s in f.world.ships if s.own)
                if scenario == 'missing':
                    f.world = replace(f.world, ships=tuple(s for s in f.world.ships if s.entity_id != 8))
                elif scenario in ('dead', 'friendly'):
                    f.world = replace(f.world, ships=tuple(
                        replace(s, **({'alive': False} if scenario == 'dead' else {'team_id': own.team_id}))
                        if s.entity_id == 8 else s for s in f.world.ships))
                elif scenario == 'hidden_assessment':
                    f.targets = [replace(t, visible=False) if t.id == 8 else t for t in f.targets]
                with self.assertRaisesRegex(ValueError, 'not currently eligible'):
                    f.prepare(main_target_override=999 if scenario == 'unknown_id' else 8)

    def test_valid_global_target_without_opportunity_stays_unresolved(self):
        f = self.legacy_fixture()
        result = f.prepare(main_target_override=9)
        order = self.orders(result)['main']
        self.assertEqual(order['target_id'], 9)
        self.assertEqual(order['action'], 'prepare')
        self.assertIn('firing_opportunity_missing', order['unresolved'])
        self.assert_passive(result)

    def structured_fixture(self):
        f = test_structured_main_aim.StructuredMainAimTests()
        f.setUp()
        f.sample(0)
        original = next(s for s in f.world.ships if not s.own)
        f.world = replace(f.world, ships=f.world.ships + (replace(original, entity_id=8, kind='Destroyer'),))
        targets = [Target(7, 'Battleship', 12., 1.),
                   Target(8, 'Destroyer', 2., 1., urgent_torpedo_threat=True)]
        opportunity = Opportunity('main', 7, f.world.sequence, f.lock.context, f.now+1, f.now,
                                  'synthetic global selection', ammo_id=42, mount_ids=(0,))
        return f, targets, [opportunity]

    def test_structured_main_receives_global_owner_despite_secondary_attention(self):
        f, targets, opportunities = self.structured_fixture()
        result = f.coordinator.prepare(f.world, f.frame, targets, opportunities,
            main_lock=f.lock, now_game=f.now, main_projection_reply=f.reply,
            main_target_override=7)
        self.assertEqual(self.orders(result)['main']['target_id'], 7)
        self.assertEqual(result['main_preparation']['target_id'], 7)
        self.assertEqual(self.orders(result)['secondary']['target_id'], 7)
        self.assert_passive(result)

    def test_structured_main_hold_does_not_reuse_existing_target_or_projection(self):
        f, targets, opportunities = self.structured_fixture()
        result = f.coordinator.prepare(f.world, f.frame, targets, opportunities,
            main_lock=f.lock, now_game=f.now, main_projection_reply=f.reply,
            main_target_override=None)
        self.assertIsNone(self.orders(result)['main']['target_id'])
        self.assertEqual(result['main_preparation']['state'], 'waiting_for_target')
        self.assertIsNone(result['world_aim_request'])
        self.assert_passive(result)

    def test_required_fast_weapon_cannot_fall_back_through_direct_coordinator_entry(self):
        f, targets, opportunities = self.structured_fixture()
        f.coordinator.require_fast_weapon=True
        result=f.coordinator.prepare(f.world,f.frame,targets,opportunities,
            main_lock=f.lock,now_game=f.now,main_projection_reply=f.reply,main_target_override=7)
        preparation=result['main_preparation']
        self.assertEqual(preparation['state'],'waiting_for_fast_weapon_observation')
        self.assertEqual(preparation['waiting_reasons'],['fast_weapon_observation_required'])
        self.assertIsNotNone(preparation['projection_decision'])
        self.assertIsNone(result['world_aim_request'])
        self.assertEqual(self.orders(result)['main']['target_id'],7)
        self.assert_passive(result)

    def test_exclusive_main_view_uses_shared_priority(self):
        f,targets,opportunities=self.structured_fixture()
        f.coordinator.exclusive_main_view=True
        result=f.coordinator.prepare(f.world,f.frame,targets,opportunities,main_lock=f.lock,
            now_game=f.now,main_projection_reply=f.reply,main_target_override=7)
        self.assertEqual(result['view_task']['target_id'],7)
        self.assertEqual(result['view_task']['weapon'],'main')
        self.assertEqual(self.orders(result)['secondary']['target_id'],7)
        self.assert_passive(result)


if __name__ == '__main__':
    unittest.main()
