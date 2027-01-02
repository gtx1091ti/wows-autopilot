"""Roles share policy, while abilities and individual model data never cross hulls."""
import json
from copy import deepcopy
from pathlib import Path
import shutil
import subprocess
from unittest import TestCase,skipUnless

from tests import test_daily_duty as duty
from tools.run_director_training import combat_stack
from wows_autopilot.combat_instruction import spec
from wows_autopilot.fleet_motion import catalogue
from wows_autopilot.fleet_weapons import battery
from wows_autopilot.ship_roles import role_for,combat_profile
from wows_autopilot.ship_identity import (
    SCHLIEFFEN,VON_ZUCKERHOFF,LIBERTAD,NAPOLI,NAPOLI_B,LATOUCHE_TREVILLE,
    SHIP_CHOICES,PORT_SHIPS,MARCEAU,KLEBER,KNIFE_SHIPS,GUNBOATS,OPEN_WATER_GUNBOATS,PAN_AMERICAN_BATTLESHIPS,GERMAN_LARGE_CRUISERS,SCHLIEFFEN_LINE)
from wows_autopilot.asymmetric_battle_plan import validate_bound_plan

ROOT=Path(__file__).resolve().parents[1]


class ShipRoleTests(TestCase):
    def test_classification_does_not_set_individual_abilities(self):
        expected={
            SCHLIEFFEN:('secondary_battleship',4,None),
            VON_ZUCKERHOFF:('secondary_battleship',4,None),
            LIBERTAD:('secondary_battleship',0,'atba_range_damage'),
            NAPOLI:('secondary_cruiser',2,None),
            NAPOLI_B:('secondary_cruiser',2,None),
            LATOUCHE_TREVILLE:('secondary_cruiser',2,'he_atba_penetration_boost'),
            **{p:('knife_destroyer',4,None) for p in KNIFE_SHIPS}}
        expected.update({p:('open_water_destroyer',n,None)for p,n in zip(OPEN_WATER_GUNBOATS,(4,0,2,2),strict=True)})
        self.assertNotIn(MARCEAU,KNIFE_SHIPS)
        expected.update({p:('secondary_battleship',0,'atba_range_damage') for p in PAN_AMERICAN_BATTLESHIPS})
        expected.update({p:('secondary_cruiser',2,None) for p in GERMAN_LARGE_CRUISERS})
        expected.update({p:('secondary_battleship',n,None) for p,n in zip(SCHLIEFFEN_LINE,(0,2,2,4),strict=True)})
        self.assertEqual(set(expected),set(PORT_SHIPS))
        for pid,(role,tubes,instruction) in expected.items():
            p=combat_profile(pid)
            self.assertEqual(p['role'],role)
            self.assertEqual(p['solver'],'knife_destroyer' if pid in KNIFE_SHIPS else
                             'open_water_gunnery' if pid in GUNBOATS else 'secondary_surface')
            self.assertEqual(p['ship_class'],catalogue()['ships'][str(pid)]['kind'])
            self.assertEqual(p['torpedo_launchers'],tubes)
            self.assertEqual(p['instruction'],instruction)
            self.assertEqual(spec(pid),battery(pid)['instruction'])
        self.assertIs(role_for(SCHLIEFFEN),role_for(LIBERTAD))
        self.assertIs(role_for(NAPOLI_B),role_for(LATOUCHE_TREVILLE))
        self.assertNotEqual(role_for(NAPOLI),role_for(LIBERTAD))
        for bad in (None,False,42,str(SCHLIEFFEN)):
            with self.assertRaises(ValueError):role_for(bad)

    def test_shared_strategy_tactics_execution_are_bound_to_the_original_ship(self):
        duty.BindingTests.setUpClass()
        stack=combat_stack({},False)
        for choice,pid in enumerate(SHIP_CHOICES[1:],1):
            if pid is None:continue
            with self.subTest(pid=pid):
                h,f=duty.BindingTests().fixture(duty.COOP,choice)
                p=h.bind(f)
                self.assertEqual(p['combat_profile'],combat_profile(pid))
                if pid in KNIFE_SHIPS:
                    from wows_autopilot.knife_runtime import KnifeRuntime
                    self.assertIs(combat_stack(p,True)[-1],KnifeRuntime)
                else:
                    self.assertEqual(combat_stack(p,True),stack)
                for k in ['solver','ship_parameter_id','role','instruction','torpedo_launchers']:
                    changed=deepcopy(p)
                    changed['combat_profile'][k]='tampered'
                    with self.assertRaises(ValueError):validate_bound_plan(changed,h.args())
                    with self.assertRaises(ValueError):combat_stack(changed,True)

    @skipUnless(shutil.which('node'),'Node required for strategy parity')
    def test_same_ship_profile_in_worker(self):
        js="""
        const fleet=require('./wows_autopilot/fleet_weapons');
        const assert=require('node:assert/strict');
        const result=JSON.parse(process.argv[1]).map(id=>{
          const model=fleet.ownModel({mounts:[]},fleet.battery(id).hulls?{identity:{hull:'A_Hull'},kinematics:{}}:null,id);
          assert.equal(model.combatProfile,fleet.combatProfile(id));
          assert.equal(model.combatProfile.torpedo_launchers,model.torpedoMounts.length);
          return model.combatProfile;
        });
        assert.throws(()=>fleet.combatProfile(1));
        process.stdout.write(JSON.stringify(result));
        """
        r=subprocess.check_output(['node','-e',js,json.dumps(list(PORT_SHIPS))],cwd=ROOT)
        self.assertEqual(json.loads(r),[combat_profile(p) for p in PORT_SHIPS])
