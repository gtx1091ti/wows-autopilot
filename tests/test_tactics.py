import json
import unittest
from pathlib import Path
from datetime import datetime,timezone
from dataclasses import replace
from wows_autopilot.tactics import TacticalEvaluator,combat_profile,relative_angle
from wows_autopilot.world_state import WorldBuilder

ROOT=Path(__file__).resolve().parents[1]

class TacticsTests(unittest.TestCase):
    def test_expanded_surface_facts_supply_torpedo_capability_without_inventing_arcs(self):
        evaluator=TacticalEvaluator(ROOT/'assets/parameters/13699633')
        profile=evaluator.profile(4272830448)  # Fletcher, outside the original detailed bundles.
        self.assertEqual(profile['parameter_name'],'PASD021_Fletcher_1943')
        self.assertTrue(profile['has_torpedoes'])
        self.assertEqual(profile['source'],'versioned_expanded_surface_facts')
        self.assertFalse(profile['effective_loadout_known'])
        self.assertTrue(all(not row['mount_firing_arcs_known'] for row in profile['battery_alternatives']))

    def test_wraparound(self):
        self.assertEqual(relative_angle(5,355),10)

    def test_schlieffen_base_and_effective_secondary_ranges_not_conflated(self):
        bundle=json.loads((ROOT/'assets/parameters/13699633/PGSB210_Schlieffen.json').read_text())
        profile=combat_profile(bundle)
        secondary=next(v for v in profile['battery_alternatives'] if v['role']=='secondary')
        self.assertEqual(secondary['base_range_km'],8.3)
        self.assertEqual(secondary['barrels'],40)
        self.assertTrue(profile['has_torpedoes'])
        self.assertFalse(profile['modifiers_applied'])

    def test_actual_bow_on_enemy_is_not_broadside_and_flank_is(self):
        frame=json.loads((ROOT/'evidence/telemetry/v2-visible-enemy.json').read_text(encoding='utf-8'))
        now=datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
        info=frame['components']['global']['battleInfo'][0]['data']
        # This single-distance record cannot measure two map axes. The test
        # deliberately supplies the reviewed training arena to assess angles.
        world=WorldBuilder(map_dimensions={'build':'13699633','map':info['mapName'],'scenario':info['scenario'],
            'width_km':36.,'height_km':36.,'source':'declared Ocean replay arena for angle test'}).build(frame,now)
        evaluator=TacticalEvaluator(ROOT/'assets/parameters/13699633')
        enemy=next(s for s in world.ships if not s.own)
        own=next(s for s in world.ships if s.own)
        enemy=replace(enemy,distance_km=8)
        world=replace(world,ships=(own,enemy))
        self.assertFalse(evaluator.assess(world,frame)['enemies'][0]['broadside_risk'])
        world=replace(world,ships=(replace(own,heading_degrees=45),enemy))
        self.assertTrue(evaluator.assess(world,frame)['enemies'][0]['broadside_risk'])
        self.assertFalse(evaluator.assess(world,frame)['actions_authorized'])
