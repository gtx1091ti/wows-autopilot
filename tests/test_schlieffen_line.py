"""13699633 tech-tree loadouts, verified resource geometry and simulated HUD only."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from unittest import TestCase

from tests import test_daily_duty as duty
from tests.test_duty_fleet_loadouts import fitted, SIGNAL, UPGRADE
from tests.test_fleet_runtime import armed
from wows_autopilot.fleet_loadout import fire_profile
from wows_autopilot.fleet_motion import bind_motion_profile, FleetModels, catalogue
from wows_autopilot.fleet_weapons import battery, torpedo_battery, secondary_battery
from wows_autopilot.game_visibility import GameVisibility
from wows_autopilot.ship_identity import (MACKENSEN,PRINZ_HEINRICH,ZIETEN,PRINZ_RUPPRECHT,SCHLIEFFEN_LINE,
                                            SHIP_CHOICES,desired_ship,supported_ship)
from wows_autopilot.torpedo_hud import torpedo_ui_snapshot
from wows_autopilot.torpedo_slot_exchange import TorpedoSlotExchange
from wows_autopilot.training_torpedo_cycle import posture_allows
from wows_autopilot.training_profile import ASYMMETRIC,consumable_profile_limits

ROOT=Path(__file__).resolve().parents[1]
# Gun height estimates, standard fire control, upgraded fire control, range, torpedo sectors.
SPECS={
    PRINZ_HEINRICH:(19.244,3650531120,3649482544,9.99,[[35,144]],[[37,135]]),
    ZIETEN:(20.956,3536236336,3535187760,12.,[[17,158]],[[17,158]]),
    PRINZ_RUPPRECHT:(17.820,3439767344,3438718768,12.,[[22,150],[25,151]],[[26,150],[29,151]])}


def launcher_frame(pid,hull):
    f=fitted(pid,hull)
    own=f['own_ship']
    own.update(alive=1,position=dict(x=0,z=0))
    f.update(sequence=3,battle_started=True,game_clock=10.,session='test',battle_serial=1)
    f['components']={'global':{'selfVehicle':[dict(entity_id=own['uiId'],data=dict(
        weapon_controller=dict(selectedWeapon=0)))]},
        'visible_entities':{str(own['uiId']):dict(mapPosition=dict(yaw=0.))}}
    # The hardpoint indices and the ammo ID do not identify the installed tube count.
    b=armed(f,pid)
    own['torpedo_modules']=[dict(currentHP=1000,position=dict(x=-1. if i%2==0 else 1.,z=1. if i<2 else -1.))
                             for i in reversed(range(len(b['torpedo'])))]
    return f


class SchlieffenLineTests(TestCase):
    def test_only_silver_members_are_added_with_stable_preferences(self):
        self.assertEqual(SCHLIEFFEN_LINE,(4078909232,4077860656,4076812080,4075763504))
        self.assertEqual((SHIP_CHOICES[24],*SHIP_CHOICES[15:18]),SCHLIEFFEN_LINE)
        for p in (3752802096,3342808880):
            self.assertFalse(supported_ship(p))
        for k in (-1,7,len(SHIP_CHOICES)):
            with self.assertRaises(ValueError):desired_ship(k)
        for p in SCHLIEFFEN_LINE:
            self.assertEqual(catalogue()['ships'][str(p)]['group'],'upgradeable')
            self.assertEqual(consumable_profile_limits(ASYMMETRIC,p),dict(damage_control=5,repair=4,hydro=3))

    def test_two_modes_and_each_fitted_hull(self):
        duty.BindingTests.setUpClass()
        for p in SCHLIEFFEN_LINE:
            for mode in (duty.ASYM,duty.COOP):
                for hull in battery(p)['hulls']:
                    with self.subTest(p=p,mode=mode,hull=hull):
                        h,item=duty.BindingTests().fixture(mode,SHIP_CHOICES.index(p))
                        own=item.frame['own_ship']
                        own['loadout']['installed_modules']['ids']=catalogue()['ships'][str(p)]['hull'][hull]['units']
                        hp=battery(p)['hulls'][hull]['health']
                        own['health'].update(health=hp,maxHealth=hp)
                        item.world=replace(item.world,ships=tuple(
                            replace(s,hp=hp,max_hp=hp) if s.own else s for s in item.world.ships))
                        plan=h.bind(item)
                        self.assertEqual(plan['motion_loadout']['hull'],hull)
                        self.assertEqual(plan['minimum_ready_guns'],3 if p==ZIETEN else 4)
                        self.assertEqual(plan['combat_profile']['main_ammunition'],'keep_selected')
                        self.assertEqual(plan['combat_profile']['solver'],'secondary_surface')
                        self.assertEqual(plan['combat_profile']['torpedo_launchers'],{PRINZ_RUPPRECHT:4,MACKENSEN:0}.get(p,2))

    def test_range_upgrade_only_changes_the_fallback_when_the_module_is_known(self):
        for p,(_,stock,top,*_) in SPECS.items():
            for hull in ('A_Hull','B_Hull'):
                f=fitted(p,hull,[UPGRADE],[SIGNAL],skills=('atba_range','gm_turn'))
                ids=f['own_ship']['loadout']['installed_modules']['ids']
                for extra,factor in [([],1.),([stock],1.),([top],1.1)]:
                    copy=deepcopy(f)
                    copy['own_ship']['loadout']['installed_modules']['ids']=ids+extra
                    bound=bind_motion_profile(copy)
                    FleetModels(bound)
                    fit=fire_profile(bound,copy)
                    self.assertAlmostEqual(fit['mainRangeScale'],factor)
                    self.assertAlmostEqual(fit['secondaryRangeScale'],1.2*1.05*1.2)
                    self.assertAlmostEqual(fit['rotationScale'],1.2)
                bound['armament']['fire_control_unit']=123
                with self.assertRaisesRegex(ValueError,'fire control module'):FleetModels(bound)
                f['own_ship']['loadout']['installed_modules']['ids']=ids+[stock,top]
                with self.assertRaisesRegex(ValueError,'conflicting fire control'):bind_motion_profile(f)

    def test_own_curves_are_platform_specific_for_shared_he_and_ap(self):
        for p,(height,*_) in SPECS.items():
            for ammo in battery(p)['shells'].values():
                visibility=GameVisibility(ROOT,'13699633',ammo['id'],own_parameter=p)
                self.assertAlmostEqual(visibility.physical_heights[0][0],height,delta=.01)
                table=json.loads((ROOT/f"assets/ballistics/13699633/{ammo['id']}.json").read_bytes())
                profile=table.get('by_ship',{}).get(str(p),table)
                self.assertEqual(profile['gun_height_m'],height)
                self.assertLess(profile['flight_fit']['max_abs_seconds'],.2)
        with self.assertRaises(ValueError):
            GameVisibility(ROOT,'13699633',battery(PRINZ_HEINRICH)['shells']['AP']['id'],own_parameter=ZIETEN)

    def test_installed_launchers_drive_hud_geometry_count_and_reload(self):
        for p,(_,_,_,reach,arcs_a,arcs_b) in SPECS.items():
            for hull,n,arcs in [('A_Hull',3,arcs_a),('B_Hull',4,arcs_b)]:
                with self.subTest(p=p,hull=hull):
                    f=launcher_frame(p,hull)
                    tubes=torpedo_battery(p,frame=f)
                    self.assertEqual([t['arc'] for t in tubes],[arc for arc in arcs for _ in range(2)])
                    self.assertEqual({t['barrels'] for t in tubes},{n})
                    self.assertEqual({t['angles'][0] for t in tubes},{3.6 if n==3 else 4.8})
                    fitted_torpedo=fire_profile(bind_motion_profile(f),f)['torpedo']
                    self.assertEqual(fitted_torpedo['reload'],140 if p==PRINZ_RUPPRECHT else 90 if n==3 else 110)
                    self.assertEqual(fitted_torpedo['speed'],50)
                    self.assertAlmostEqual(fitted_torpedo['rangeKm'],reach)
                    hud=torpedo_ui_snapshot(f,f['sequence'],reach)
                    self.assertEqual(hud['ready_launchers'],list(range(len(tubes))))
                    self.assertEqual({t['mount']['barrels'] for t in hud['launchers']},{n})
                    self.assertEqual([t['observed_side'] for t in hud['launchers']],['port','starboard']*len(arcs))
                    keys=[]
                    TorpedoSlotExchange().advance(f,10.,'8',keys.append)
                    self.assertEqual(keys,['3'])
                    f['own_ship']['health']['maxHealth']=battery(p)['hulls']['B_Hull' if n==3 else 'A_Hull']['health']
                    self.assertFalse(torpedo_ui_snapshot(f,3,reach)['ready_launchers'])
                    TorpedoSlotExchange().advance(f,10.,'8',keys.append)
                    self.assertEqual(keys,['3'])

    def test_same_ship_and_bearing_different_hull_clearance(self):
        for p,index,angle in [(PRINZ_HEINRICH,1,36.),(PRINZ_RUPPRECHT,1,24.),(PRINZ_RUPPRECHT,3,27.)]:
            review=dict(launcherPaths=[dict(index=index,track=dict(waterPath='water',mapBearingDeg=angle),
                                             spread=dict(clearCount=3))])
            self.assertTrue(posture_allows(launcher_frame(p,'A_Hull'),review))
            self.assertFalse(posture_allows(launcher_frame(p,'B_Hull'),review))
        self.assertEqual(list(torpedo_battery(MACKENSEN)),[])
        for pid in SCHLIEFFEN_LINE[1:]:
            with self.assertRaisesRegex(ValueError,'installed hull'):torpedo_battery(pid)
        a,b=[secondary_battery(PRINZ_HEINRICH,hull=k) for k in ('A_Hull','B_Hull')]
        self.assertNotEqual({m['ammoName'] for m in a['mounts']},{m['ammoName'] for m in b['mounts']})
