import math
import unittest

from tests import test_impact_aim_policy as poses
from tests.test_impact_aim_policy import pose
from wows_autopilot.coarse_aim_points import ShipDimensions,world_offset_to_ship
from wows_autopilot.fleet_weapons import battery
from wows_autopilot.impact_aim_policy import cruiser_he_region
from wows_autopilot.main_ammunition import MainHESelection,selected_shell
from wows_autopilot.ship_identity import NAPOLI,NAPOLI_B,LATOUCHE_TREVILLE,LIBERTAD,SCHLIEFFEN,VON_ZUCKERHOFF
from wows_autopilot.structured_lead import relative_lead


def frame(ship,kind='AP',sequence=1,mode=0):
    data=battery(ship)['shells'][kind]
    return dict(sequence=sequence,game_version='15,11,0,13699633',battle_started=True,
                own_ship=dict(uiId=41,alive=1,parameter_binding=dict(parameter_id=ship),
                              fire_control=dict(selected_ammo_ids=dict(main=data['id']),
                                                ammo_parameters=dict(main=dict(data)))),
                components={'global':{'selfVehicle':[dict(entity_id=41,data=dict(selectedAmmo=0,selectedNextAmmo=0,
                                      weapon_controller=dict(selectedWeapon=mode)))]}})


class CruiserHETests(unittest.TestCase):
    def test_exact_ship_and_shell_ack_can_precede_target_acquisition(self):
        for ship in (NAPOLI,NAPOLI_B,LATOUCHE_TREVILLE):
            with self.subTest(ship=ship):
                state=MainHESelection(ship)
                events=[];keys=[]
                def tick(f,t,allowed=True):
                    return state.update(f,{'state':'decoded_ui_observation'},t,
                        may_press=allowed,send=keys.append,events=events,budget=6-len(keys))
                self.assertFalse(tick(frame(ship),0.,False))
                self.assertFalse(tick(frame(ship,mode=2),.1))
                self.assertFalse(keys)
                for t in (.2,.23,.28,.33,.4,.65):
                    self.assertFalse(tick(frame(ship),t))
                self.assertEqual(keys,[1,2])
                self.assertFalse(tick(frame(ship,'HE',1),.7))
                self.assertTrue(tick(frame(ship,'HE',2),.8))
                self.assertTrue(tick(frame(ship,'HE',3),1.3))
                self.assertEqual(keys,[1,2])
                bad=frame(ship,'HE',4)
                bad['own_ship']['fire_control']['ammo_parameters']['main']['ammoType']='AP'
                self.assertIsNone(selected_shell(bad,ship))
                self.assertFalse(tick(bad,1.8))
                self.assertEqual(events[-1]['state'],'awaiting_battery')
        for ship in (LIBERTAD,SCHLIEFFEN,VON_ZUCKERHOFF):
            with self.assertRaises(ValueError):MainHESelection(ship)

    def test_no_blind_retry_storm_or_extra_press_on_he(self):
        state=MainHESelection(NAPOLI);keys=[]
        for i in range(80):
            state.update(frame(NAPOLI,sequence=i//5+1),{'state':'decoded_ui_observation'},i*.1,
                         may_press=True,send=keys.append,events=[],budget=6-len(keys))
        self.assertEqual(keys,[1,2,1,2])
        self.assertEqual(state.status,'he_not_confirmed')
        self.assertTrue(state.update(frame(NAPOLI,'HE',20),{'state':'decoded_ui_observation'},9.,
                        may_press=True,send=keys.append,events=[],budget=0))
        self.assertEqual(len(keys),4)

    def test_side_and_end_points_remain_above_the_main_belt(self):
        hull=ShipDimensions(210.,11.,1.)
        for kind in ('Cruiser','Battleship','AirCarrier'):
            for end in ('bow','stern'):
                for dist in (2.,7.,11.,18.):
                    last=None
                    for angle in range(91):
                        s=cruiser_he_region(kind,pose(angle,dist,end),hull)
                        _,height,z=s['anchor_m']
                        self.assertGreater(height,8.6)
                        self.assertLessEqual(height,12.)
                        if last is not None:self.assertLess(abs(z-last),2.)
                        last=z
                        if angle>=55:
                            self.assertEqual(z,0.)
                            self.assertEqual(s['selected_part'],'upper_belt')
                        if dist<=5 and angle<=12:
                            self.assertEqual(s['selected_part'],end)
                            self.assertEqual(math.copysign(1,z),1 if end=='bow' else -1)
                        if dist>=13:self.assertEqual(z,0.)
        self.assertIsNone(cruiser_he_region('Destroyer',pose(),hull))

    def test_first_contact_requires_bound_shell_target_and_build(self):
        # 22_Tierra_del_Fuego, frames 480–590. Repeated stern shots at
        # Veneto: 21 shatters in three distinct groups of eight hits.
        v=ShipDimensions(238.85,6.2,parameter_id=4181669616)
        p=pose(7.35,2.34,'stern')
        for own in (LATOUCHE_TREVILLE,NAPOLI,NAPOLI_B):
            ammo=battery(own)['shells']['HE']['id']
            def region(ship=v,kind='Battleship',aid=ammo,build='13699633',impact=p):
                return cruiser_he_region(kind,impact,ship,ammo_id=aid,build=build)
            z=region()
            self.assertGreater(z['he_first_contact_weight'],.5)
            self.assertGreater(z['anchor_m'][1],v.deck_height)
            self.assertLess(abs(z['anchor_m'][2]),.13*v.length)
            self.assertFalse(z['weapon_release_authorized'])
            for q in (region(build='new'),region(aid=None),region(aid=battery(own)['shells']['AP']['id']),
                      region(ShipDimensions(238.85,6.2,parameter_id=-1)),
                      region(impact=pose(20,10,'stern')),region(kind='Cruiser'),region(kind='AirCarrier')):
                self.assertEqual(q['he_first_contact_weight'],0.)
            self.assertIsNone(region(kind='Destroyer'))
        # A thin extremity at the same relative pose retains its old
        # reference when no improvement is measured in either orientation.
        other=ShipDimensions(247.,8.,parameter_id=4181669712)
        ref=pose(6,2,'stern')
        self.assertEqual(region(other,aid=battery(LATOUCHE_TREVILLE)['shells']['HE']['id'],impact=ref)['anchor_m'],
                         cruiser_he_region('Battleship',ref,other)['anchor_m'])

    def test_first_contact_interpolates_across_projection_cells(self):
        d=ShipDimensions(238.85,6.2,parameter_id=4181669616)
        def point(theta,r):
            end='bow' if theta<=90 else 'stern'
            p=pose(min(theta,180-theta),r,end)
            q=cruiser_he_region('Battleship',p,d,build='13699633',
                                ammo_id=battery(LATOUCHE_TREVILLE)['shells']['HE']['id'])
            self.assertIn(q['selected_part'],q['candidate_groups'][0])
            return q['anchor_m']
        for theta in (5,10,20,40,60,90,140,170,175):
            for r in (2,3,4,5,6,8,10):
                self.assertLess(math.dist(point(theta-1.e-6,r),point(theta+1.e-6,r)),.001)
                self.assertLess(math.dist(point(theta,r-1.e-6),point(theta,r+1.e-6)),.001)

    def test_anchor_rotates_at_impact_without_changing_lead(self):
        hull=ShipDimensions(210.,10.)
        state=poses.ImpactAimPolicyTests().state()
        state.update(heading_radians=.5,turn_rate_rad_s=.04,velocity_km_s=(.012,.035))
        anchor=cruiser_he_region('Battleship',pose(15,5,'stern'),hull)['anchor_m']
        first=relative_lead(state,hull,3.,native_unit_km=.03,aim_part='stern',anchor_m=anchor)
        ref=relative_lead(state,hull,3.,native_unit_km=.03,aim_part='upper_belt')
        local=world_offset_to_ship(tuple((x-y)*15 for x,y in zip(first['offset_native_world'],ref['offset_native_world'])),.62)
        self.assertAlmostEqual(local[0],0.)
        self.assertAlmostEqual(local[2],anchor[2])
        self.assertAlmostEqual(first['aim_height_m'],anchor[1])
