import unittest
from dataclasses import replace

from wows_autopilot.execution import AgentBudget, Capabilities, Gate
from wows_autopilot.model import Contact, Consumable, MapGeometry, Observation, OwnShip, Profile, Torpedo, decode_observation
from wows_autopilot.navigation import angle_delta, evaluate, inside, land_clearance, plan
from wows_autopilot.policy import Controller


def battle(**kwargs):
    base = Observation('f1', 100, 'battle', 1,
        own=OwnShip(0, 0, 0, .08, 70000, 80000),
        map=MapGeometry('synthetic-open-water', (-20, -20, 20, 20), verified=True),
        battle_id='b1', mode='asymmetric', ship='Schlieffen')
    return replace(base, **kwargs)


def enemy(id='enemy', **kwargs):
    return replace(Contact(id, 'BB', 0, 9, 100, line_of_sight=True, secondary_arc=True, marker=(400, 300)), **kwargs)


class PolicyTests(unittest.TestCase):
    def test_near_torpedo_destroyer_overrides_low_hp_battleship(self):
        obs = battle(contacts=(enemy('bb', hp_fraction=.01), enemy('dd', kind='DD', x=2, y=3, torpedo_capable=True)))
        result = Controller().decide(obs, 100)
        self.assertEqual(result.metrics['secondary_target'], 'dd')
        self.assertIn('secondary_lock', [a.kind for a in result.actions])

    def test_near_torpedo_cruiser_overrides_distant_destroyer(self):
        obs = battle(contacts=(enemy('dd', kind='DD'), enemy('ca', kind='CA', y=4, torpedo_capable=True)))
        self.assertEqual(Controller().decide(obs, 100).metrics['secondary_target'], 'ca')

    def test_allied_hidden_stale_future_uncertain_contacts_excluded(self):
        variants = [enemy('ally', team='ally'), enemy('hidden', visible=False), enemy('old', observed_at=90),
                    enemy('future', observed_at=101), enemy('uncertain', confidence=.4)]
        result = Controller().decide(battle(contacts=tuple(variants)), 100)
        self.assertEqual(result.metrics['visible_enemies'], 0)
        self.assertFalse(result.actions)

    def test_lock_is_not_assumed_until_observed_and_dwell_has_emergency_override(self):
        c = Controller()
        old, new = enemy('old'), enemy('new', kind='DD', hp_fraction=.1)
        own = replace(battle().own, secondary_target='old')
        obs = battle(own=own, contacts=(old, new))
        self.assertEqual(c.decide(obs, 100).metrics['secondary_target'], 'old')
        urgent = replace(new, y=3, torpedo_capable=True)
        self.assertEqual(c.decide(replace(obs, contacts=(old, urgent)), 100).metrics['secondary_target'], 'new')
        self.assertEqual(c.confirmed_lock, 'old')

    def test_target_outside_arc_not_selected(self):
        obs = battle(contacts=(enemy('blocked', secondary_arc=False),))
        self.assertIsNone(Controller().decide(obs, 100).metrics['secondary_target'])

    def test_no_blind_main_fire(self):
        obs = battle(own=replace(battle().own, main_ready=True), contacts=(enemy(),))
        self.assertNotIn('main_fire', [a.kind for a in Controller().decide(obs, 100).actions])
        verified = replace(obs, contacts=(enemy(main_aim_verified=True, main_aim_error=.2),))
        self.assertIn('main_fire', [a.kind for a in Controller().decide(verified, 100).actions])

    def test_flood_hydro_and_heal_use_actual_charge_state(self):
        available = Consumable(True, False, 2)
        own = replace(battle().own, flooding=True, hp=30000, healable_hp=15000,
                      consumables={k: available for k in ('damage_control', 'repair', 'hydro')})
        obs = battle(own=own, contacts=(enemy(kind='DD', y=3, torpedo_capable=True),))
        names = {a.payload['name'] for a in Controller().decide(obs, 100).actions if a.kind == 'consumable'}
        self.assertEqual(names, {'damage_control', 'repair', 'hydro'})
        empty = replace(own, consumables={k: Consumable(True, False, 0) for k in names})
        self.assertNotIn('consumable', [a.kind for a in Controller().decide(replace(obs, own=empty), 100).actions])

    def test_single_fire_does_not_waste_damage_control(self):
        own = replace(battle().own, fires=1, consumables={'damage_control': Consumable(True, False, 2)})
        self.assertNotIn('consumable', [a.kind for a in Controller().decide(battle(own=own), 100).actions])

    def test_stale_frames_and_focus_loss_do_not_emit_actions(self):
        for obs, now in [(battle(), 102), (battle(), 99), (battle(focused=False), 100), (battle(confidence=.5), 100)]:
            self.assertFalse(Controller().decide(obs, now).actions)

    def test_unknown_map_has_no_navigation(self):
        result = Controller().decide(battle(map=None, contacts=(enemy(),)), 100)
        self.assertEqual(result.state, 'map_required')
        self.assertNotIn('navigate', [a.kind for a in result.actions])

    def test_daily_loop_stops_only_on_observed_cumulative_goal(self):
        c = Controller(replace(Profile(), calibrated=True))
        obs = battle(phase='port', daily_period='server-period-1', daily_xp=3240, daily_goal=37000)
        self.assertEqual(c.decide(obs, 100).state, 'queue')
        self.assertEqual(c.decide(replace(obs, phase='results'), 100).state, 'return_port')
        self.assertEqual(c.decide(replace(obs, daily_xp=36999), 100).state, 'queue')
        self.assertEqual(c.decide(replace(obs, daily_xp=37000), 100).state, 'complete')
        self.assertEqual(c.decide(replace(obs, daily_xp=None), 100).state, 'read_daily_progress')
        # A new game day must be read afresh; prior completion is not latched forever.
        self.assertEqual(c.decide(replace(obs, daily_period='server-period-2', daily_xp=0), 100).state, 'queue')

    def test_uncalibrated_profile_does_not_queue(self):
        obs = battle(phase='port', daily_period='day', daily_xp=3240, daily_goal=37000)
        self.assertEqual(Controller().decide(obs, 100).state, 'calibration_required')


class NavigationTests(unittest.TestCase):
    def test_angles_wrap(self):
        self.assertEqual(angle_delta(5, 355), 10)
        self.assertEqual(angle_delta(355, 5), -10)

    def test_polygon_distance_and_bounds(self):
        poly = ((-1, 1), (1, 1), (1, 2), (-1, 2))
        geometry = MapGeometry('test', (-5, -5, 5, 5), (poly,), True)
        self.assertTrue(inside(0, 1.5, poly))
        self.assertLess(land_clearance(0, 1.5, geometry), 0)
        self.assertEqual(land_clearance(0, 0, geometry), 1)

    def test_avoids_forward_island(self):
        obs = battle(nav_goal=(0, 10), map=MapGeometry('synthetic-island', (-20, -20, 20, 20),
                     (((-.5, 1.6), (.5, 1.6), (.5, 2.4), (-.5, 2.4)),), True))
        result = plan(obs, [], [], None, Profile())
        straight = evaluate(obs, [], [], None, 0, 1, Profile())
        self.assertGreater(straight['collision_risk'], 0)
        self.assertEqual(result['collision_risk'], 0)

    def test_island_inside_stopping_distance_reports_residual_risk(self):
        obs = battle(nav_goal=(0, 10), map=MapGeometry('synthetic-too-close', (-20, -20, 20, 20),
                     (((-.5, 1.2), (.5, 1.2), (.5, 2), (-.5, 2)),), True))
        result = Controller().decide(obs, 100)
        self.assertEqual(result.state, 'recover')
        self.assertGreater(result.metrics['navigation']['collision_risk'], 0)

    def test_reduces_existing_broadside_risk(self):
        obs = battle(contacts=(enemy(x=7, y=0),))
        result = plan(obs, obs.contacts, [], obs.contacts[0], Profile())
        straight = evaluate(obs, obs.contacts, [], obs.contacts[0], 0, 1, Profile())
        self.assertLess(result['broadside_exposure'], straight['broadside_exposure'])
        self.assertGreater(result['broadside_exposure'], 0, 'existing exposure cannot disappear instantly')

    def test_crossfire_reports_remaining_risk(self):
        obs = battle(contacts=(enemy('east', x=7, y=0), enemy('north', x=0, y=7)))
        result = Controller().decide(obs, 100)
        # Planner evaluates actual turning path; it must never claim absolute prevention.
        self.assertGreater(result.metrics['navigation']['broadside_exposure'], 0)
        self.assertEqual(result.state, 'recover')

    def test_torpedo_intercept_changes_path(self):
        torpedo = Torpedo(0, 3, 0, -.1, 100)
        obs = battle(nav_goal=(0, 10), torpedoes=(torpedo,))
        result = plan(obs, [], [torpedo], None, Profile())
        straight = evaluate(obs, [], [torpedo], None, 0, 1, Profile())
        self.assertLess(result['torpedo_risk'], straight['torpedo_risk'])


class ExecutionTests(unittest.TestCase):
    def lock_action(self, obs):
        return next(a for a in Controller().decide(obs, 100).actions if a.kind == 'secondary_lock')

    def test_unsupported_ctrl_click_rejected(self):
        obs = battle(contacts=(enemy(),))
        gate = Gate(Capabilities(key_press=True, click=True))
        ok, reason = gate.check(self.lock_action(obs), obs, 100)
        self.assertFalse(ok)
        self.assertIn('modifier_click', reason)

    def test_no_retry_until_feedback_and_frame_refresh(self):
        obs = battle(contacts=(enemy(),))
        gate = Gate(Capabilities(modifier_click=True))
        action = self.lock_action(obs)
        self.assertTrue(gate.check(action, obs, 100)[0])
        gate.submitted(action, 100)
        self.assertFalse(gate.check(action, obs, 100)[0])
        refreshed = replace(obs, frame_id='f2', observed_at=100.5)
        self.assertEqual(gate.acknowledge(refreshed), [])
        self.assertFalse(gate.check(replace(action, frame_id='f2'), refreshed, 100.5)[0])
        self.assertEqual(gate.overdue(104), ['secondary_lock'])
        confirmed = replace(refreshed, own=replace(obs.own, secondary_target='enemy'))
        self.assertEqual(gate.acknowledge(confirmed), ['secondary_lock'])

    def test_budget_bounds_repeated_agent_requests(self):
        budget = AgentBudget(limit=2, cooldown=30)
        self.assertTrue(budget.reserve(100, 1))
        self.assertFalse(budget.reserve(200, 1), 'pending request must not duplicate')
        budget.finish()
        self.assertFalse(budget.reserve(101, 1))
        self.assertTrue(budget.reserve(131, 1))
        budget.finish()
        self.assertFalse(budget.reserve(200, 1))

    def test_decoder_rejects_nan(self):
        with self.assertRaises(ValueError):
            decode_observation({'observed_at': float('nan')})


if __name__ == '__main__':
    unittest.main()
