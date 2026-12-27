import copy,json,unittest
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock
from tests import test_combat_loop
from tests.test_combat_loop import FakeInput
from wows_autopilot.weapon_orders import Target,Opportunity,plan_weapon_orders
from wows_autopilot.weapon_ui import weapon_subject
from wows_autopilot.tactics import combat_profile

ROOT=Path(__file__).resolve().parents[1]


class Provider:
    offline_only=True
    def __init__(self,target=None):self.target=target
    def observe(self,world,frame,motion,current,assessment,objective,legacy_focus):
        own=next(s for s in world.ships if s.own)
        target=self.target or next(s.entity_id for s in world.ships if s.alive and s.team_id!=own.team_id)
        return {'focus_id':target,'legacy_focus_id':legacy_focus,'suggested_controls':{'telegraph':2,'rudder':-1},
            'proposal':{'strategy':{'goal':'engage_or_pursue','phase':'combat'},'tactical':{'target':str(target),'side':1},
                'diagnostics':{'forecastPressure':.5},'integrationVetoes':['offline_only']}}


class FoundationCombatIntegrationTests(unittest.TestCase):
    def test_combined_batteries_keep_their_real_target_during_a_different_protected_course(self):
        t={'target':'2','side':1,'mode':'track','angle':135,'gear':2}
        p={'tactical':t,'execution':{'fireTarget':'1'}}
        targets=[Target(1,'Battleship',3.1,.45),Target(2,'Battleship',8.2,.72)]
        orders=plan_weapon_orders(targets,[],'battle',1,10,main_target_override=1,
            strategic_mark_target=int(weapon_subject(p)),mark_limit_km=12,unified_priority=True)
        self.assertEqual({o.target_id for o in orders if o.weapon in ('main','secondary')},{1})
        self.assertEqual(t['target'],'2')
        p['execution']['fireTarget']=None
        self.assertEqual(weapon_subject(p),'2')
        self.assertIsNone(weapon_subject({}))

    def fixture(self):
        base=test_combat_loop.CombatLoopTests();base.setUp();controller=base.c
        controller.decision_provider=Provider()
        controller.weapons=NS(ui_schema=json.loads((ROOT/'assets/ui/13699633/weapon-ui-schema.json').read_text()))
        return base,controller

    def test_provider_controls_real_combat_loop_target_navigation_and_main_order(self):
        base,c=self.fixture();c.planner.decide=Mock(side_effect=AssertionError('legacy planning overwrote foundation'))
        d=c.prepare(base.f,0,base.now,planning_only=True)
        self.assertEqual(d['navigation']['control'],{'telegraph':2,'rudder':-1})
        self.assertTrue(d['offline_only']);self.assertIsNone(d['view_action'])
        self.assertEqual(d['tactical_intent']['strategy']['phase'],'combat')
        main=next(o for o in d['weapon_preparation']['orders'] if o['weapon']=='main')
        self.assertEqual(main['target_id'],d['focus_id']);self.assertFalse(main['weapon_release_authorized'])

    def test_all_execution_entry_points_refuse_offline_provider_before_io(self):
        base,c=self.fixture();d=c.prepare(base.f,0,base.now,planning_only=True);io=FakeInput()
        for call in [lambda:c.execute(d,io,0),lambda:c.tick_main(io),lambda:c.commit_main(io,lambda _:None),
                     lambda:c.refresh_main(d,None,None,None,0,anchor_game=0,anchor_monotonic=0),
                     lambda:c.prepare(base.f,0,base.now,planning_only=False)]:
            with self.assertRaisesRegex(ValueError,'offline|replay'):call()
        self.assertEqual(io.actions,[])

    def test_offline_decision_cannot_be_executed_after_provider_detached(self):
        base,c=self.fixture();d=c.prepare(base.f,0,base.now,planning_only=True);io=FakeInput()
        c.decision_provider=None
        with self.assertRaisesRegex(ValueError,'offline'):
            c.execute(d,io,0)
        self.assertEqual(io.actions,[])

    def test_ineligible_provider_target_is_rejected(self):
        base,c=self.fixture();c.decision_provider.target=999999
        with self.assertRaisesRegex(ValueError,'ineligible'):c.prepare(base.f,0,base.now,planning_only=True)

    def test_secondary_mark_follows_strategic_target_through_emergency_retarget(self):
        targets=[Target(1,'Battleship',10,1),Target(2,'Destroyer',1.8,1,urgent_torpedo_threat=True)]
        op=Opportunity('main',1,1,'battle',11,10,'global focus')
        orders=plan_weapon_orders(targets,[op],'battle',1,10,main_target_override=1)
        self.assertEqual(next(o.target_id for o in orders if o.weapon=='main'),1)
        self.assertEqual(next(o.target_id for o in orders if o.weapon=='secondary'),1)
        switched=plan_weapon_orders(targets,[op],'battle',1,10,locked_secondary=1,main_target_override=2)
        self.assertEqual({o.target_id for o in switched if o.weapon in ('main','secondary')},{2})
        legacy=plan_weapon_orders(targets,[op],'battle',1,10)
        self.assertEqual(next(o.target_id for o in legacy if o.weapon=='main'),2)

    def test_global_hold_and_removed_target_cannot_be_replaced_by_local_allocator(self):
        target=Target(2,'Destroyer',1.8,1,urgent_torpedo_threat=True)
        orders=plan_weapon_orders([target],[],'battle',1,10,main_target_override=None)
        self.assertIsNone(next(o.target_id for o in orders if o.weapon=='main'))
        with self.assertRaisesRegex(ValueError,'not currently eligible'):
            plan_weapon_orders([target],[],'battle',1,10,main_target_override=99)

    def test_shimakaze_nonstandard_components_still_report_torpedo_capability(self):
        p=ROOT/'assets/parameters/13699633/PJSD012_Shimakaze_1943.json'
        profile=combat_profile(json.loads(p.read_text()))
        self.assertTrue(profile['has_torpedoes'])
        self.assertTrue(any(b['role']=='main' for b in profile['battery_alternatives']))


if __name__=='__main__':unittest.main()
