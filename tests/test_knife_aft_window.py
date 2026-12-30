"""Izumo aft transition. Synthetic hull motion with actual launcher and ship tables."""
from dataclasses import replace
from unittest import TestCase

from wows_autopilot.ship_identity import KLEBER_FAMILY
from tests.test_knife_duty import KLEBER, FULL, ANCHOR, boat, contact, mounts, sea, ledger
from wows_autopilot.knife_fire import plan_release,MAX_DISTANCE,guarded_reach
from wows_autopilot.knife_geometry import XY
from wows_autopilot.knife_pass import opportunities,remaining_bank,opening_bank
from wows_autopilot.knife_policy import RELOAD

IZUMO=4272895696


def scene(pid=KLEBER,side=-1):
    model,kit,own=boat(pid)
    pose=model.advance(own,FULL,.2)
    q=replace(contact(39,side*2.35,-.2,angle=180.,kn=13.,pid=IZUMO),hp=71240.,max_hp=76500.)
    spent={a.key:RELOAD for a in kit.weapons if a.side!=side}
    racks=mounts(kit,spent,side*90.%360)
    inventory=replace(ledger(kit).observe(10.,racks),spent=frozenset(spent))
    return model,kit,own,pose,q,racks,inventory


class AftWindowTests(TestCase):
    def test_both_banks_require_all_lanes_on_large_crossing_ship(self):
        for pid in KLEBER_FAMILY:
            for side in (-1,1):
                model,kit,own,pose,q,rc,state=scene(pid,side)
                water=sea()
                offer,=opportunities(kit,pose,[q],state,rc,water,[],10.)
                self.assertTrue(offer.full_pattern)
                self.assertEqual((offer.side,offer.coverage),(side,3))
                cam=(q.pos-ANCHOR).bearing()
                def fire(*,enabled=True,lock=True,ally=False):
                    tubes=mounts(kit,{k:RELOAD for k in state.spent},cam)
                    friends=[(ANCHOR+XY(side*3.75,-1.29),XY(0,0),.4)] if ally else []
                    return plan_release(kit,own,model,FULL,q,side,tubes,cam,water,friends,
                        lock=lock,selected=True,angular=True,full_pattern=enabled,convergence=1.177)
                for _ in range(6):
                    answer=fire()
                    if answer.fire:break
                    cam=answer.yaw
                self.assertTrue(answer.fire,answer)
                self.assertGreater(answer.distance,MAX_DISTANCE)
                self.assertEqual(answer.guarded,3)
                self.assertFalse(fire(enabled=False).fire)
                self.assertFalse(fire(lock=False).fire)
                self.assertFalse(fire(ally=True).fire)

    def test_no_blanket_extension_for_fresh_banks_destroyers_or_untracked_targets(self):
        _,kit,own,pose,q,racks,state=scene()
        water=sea()
        for victim,active in [(replace(q,kind='Destroyer'),state),(replace(q,tracked=False),state),
                (replace(q,hp=0),state),(replace(q,pos=ANCHOR+XY(-5.25,0.)),state),
                (replace(q,heading=90.),state),(q,replace(state,spent=frozenset()))]:
            self.assertFalse(opportunities(kit,pose,[victim],active,racks,water,[],10.))
        both=mounts(kit)
        self.assertIsNone(remaining_bank(ledger(kit).observe(1.,both),both))

    def test_only_shorten_terrain_to_a_proven_contact(self):
        model,kit,own,pose,q,racks,state=scene()
        water=sea()
        water.field.field[:]=-1.
        self.assertFalse(opportunities(kit,pose,[q],state,racks,water,[],10.))
        baseline=guarded_reach(kit,q,10.,None)
        self.assertGreater(baseline,2.)
        from types import SimpleNamespace as NS
        self.assertEqual(guarded_reach(kit,q,10.,NS(protected_reach=1.9)),1.9)
        for hit in (NS(protected_reach=0.),NS(protected_reach=kit.reach+2.)):
            self.assertEqual(guarded_reach(kit,q,10.,hit),baseline)
        simple=replace(q,kind='Destroyer')
        self.assertEqual(guarded_reach(kit,simple,10.,NS(protected_reach=1.9)),baseline)

    def test_a_turn_pretrains_an_aft_bank_without_changing_the_route(self):
        _,kit,own,_,q,_,state=scene()
        tubes=mounts(kit,{k:RELOAD for k in state.spent},cam=342.)
        q=replace(q,pos=ANCHOR+XY(.72,-1.10),heading=60.,velocity=XY(.019,.01))
        path=tuple((20.,20.+i*.035,(-5.*i)%360.)for i in range(1,33))
        hint=opening_bank(kit,own,path,[q],state,tubes,sea(),[],10.)
        self.assertIsNotNone(hint)
        self.assertEqual(hint[1:],(q.id,-1))
        self.assertFalse(state.ram)
        self.assertFalse(opening_bank(kit,own,path,[q],replace(state,pending=('pending',)),tubes,sea(),[],10.))
