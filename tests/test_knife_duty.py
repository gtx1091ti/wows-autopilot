"""No GUI, client or keyboard. All duty hulls use the actual runtime trajectory and tube tables."""
import json
from dataclasses import replace
from math import degrees
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import TestCase

import numpy as np

from wows_autopilot.control_rollout import Controls, MotionState
from wows_autopilot.fleet_motion import fleet_model, resolve
from wows_autopilot.knife_fire import plan_release, path_clear
from wows_autopilot.knife_geometry import XY, KNOT, centre, unit, difference
from wows_autopilot.knife_motion import HelmResponse
from wows_autopilot.knife_navigation import Water
from wows_autopilot.knife_observation import knife_kit, read_racks, size, ContactHistory
from wows_autopilot.knife_policy import (PassPolicy, Salvos, Target, Rack, meeting,
    intercept, READY, RELOAD, WORK, DESTROYED, PORT)
from wows_autopilot.ship_identity import KLEBER, MARCEAU, LIBERTAD, KLEBER_FAMILY

FULL=Controls(4,0)
OBJECTIVE=XY(20.,33.)
ANCHOR=XY(20.,20.)


def sea():
    return Water(NS(field=np.full((401,401),10.),width=40.,height=40.,
                    x0=-20.,n0=20.,dx=.1,dn=.1))


def archived_marceau():
    """Frozen test data only. Runtime identity and loadout admission must reject it."""
    from wows_autopilot.knife_observation import Hardware,Kit
    data=json.loads((Path(__file__).parent/'fixtures/dd-marceau-reference-kit.json').read_bytes())
    parts=[]
    for row in data['weapons']:
        parts.append(Hardware(**dict(row,offset=XY(*row['offset']),sector=tuple(row['sector']),
                                     hud=tuple(row['hud']),fan=tuple(row['fan']))))
    return Kit(**dict(data,weapons=tuple(parts)))


def boat(pid=KLEBER,speed=None):
    model=HelmResponse(fleet_model(resolve(pid,boost=True))[0])
    p=model.parameters.propulsion
    kit=knife_kit(pid,[],[])
    own=MotionState(*ANCHOR,0.,p.max_forward if speed is None else speed,0.,0.,p.power_forward,4)
    return model,kit,own


def contact(uid=1,x=.9,y=1.,angle=180.,kn=30.,kind='Battleship',pid=LIBERTAD):
    return Target(uid,pid,kind,ANCHOR+XY(x,y),unit(angle)*(kn*KNOT),angle,*size(pid),tracked=True)


def mounts(kit,states=None,cam=0.,heading=0.,aligned=True):
    # Synthetic boresight to a finite-distance wide camera, real offsets.
    return tuple(Rack(m.key,m.side,(states or {}).get(m.key,READY),1800.,0,
                      (unit(cam)*1.177-m.offset.rotated(heading)).bearing(),aligned,
                      m.offset,m.sector,m.dps,m.fan,m.interval) for m in kit.weapons)


def ledger(kit):
    return Salvos((m.key,m.side) for m in kit.weapons)


def choose(policy,own,targets,book,racks,now=2.):
    return policy.choose(own,.145,targets,book.snapshot(),racks,OBJECTIVE,now,width=40.,height=40.)


def aim(kit,model,own,q,side,states=None,**extra):
    water=extra.get('water') or sea()
    cam=(q.pos-centre(own)).bearing()
    for _ in range(8):
        racks=mounts(kit,states,cam,own.heading_deg)
        sol=plan_release(kit,own,model,FULL,q,side,racks,cam,water,
                         extra.get('friends',()),lock=extra.get('lock',True),selected=extra.get('selected',True))
        if sol.yaw is None or abs(difference(sol.yaw,cam))<.001:
            break
        cam=sol.yaw
    return sol
class OrderTests(TestCase):
    def setUp(self):
        self.model,self.kit,self.own=boat()
        self.book=ledger(self.kit)
        self.policy=PassPolicy()
        self.racks=mounts(self.kit)
        self.book.observe(1.,self.racks)

    def order(self,*targets,t=2.):
        return choose(self.policy,self.own,targets,self.book,self.racks,t)

    def fire(self,key,t):
        group=next(m for m in self.racks if m.key==key)
        eligible=tuple(m.key for m in self.racks if m.ready and m.side==group.side)
        self.book.submitted(t,eligible,101)
        self.assertFalse(self.book.snapshot().ram)
        self.racks=tuple(replace(m,state=RELOAD) if m.key==key else m for m in self.racks)
        return self.book.observe(t+.23,self.racks)

    def test_armed_ship_takes_overtaking_shot_and_reacquires_a_passed_ship(self):
        forward=contact(7,1.,5.)
        running=contact(3,.3,.32,angle=0.,kn=22.)
        astern=contact(8,.3,-.2)
        stopped=contact(4,.1,.8,kn=0.)
        reversing=replace(running,id=5,heading=180.)
        for v in (running,astern,stopped,reversing):
            self.assertFalse(meeting(self.own,v))
        order=self.order(running,astern,stopped,reversing,forward)
        self.assertEqual((order.phase,order.target.id,order.side),('pass',3,1))
        self.assertEqual(order.reason,'closing_intercept')
        result=self.order(replace(astern,id=3),forward,t=4.)
        self.assertEqual((result.phase,result.target.id),('pass',7))
        # No permanent exclusion on a previous pass. With no cheaper
        # option a turn is planned while the live sight still vetoes fire.
        q=self.order(replace(astern,id=7),t=5.)
        self.assertEqual((q.target.id,q.phase),(7,'pass'))
        self.assertGreater(abs(difference(q.course,self.own.heading_deg)),90.)
        self.assertFalse(aim(self.kit,self.model,self.own,q.target,q.side).fire)

    def test_only_an_observed_track_can_enter_the_weapon_phase(self):
        approaching=contact(81)
        self.assertIsNone(self.order(replace(approaching,tracked=False)).target)
        for other in (contact(82,x=-.1,y=2.,angle=91.),
                      contact(82,y=2.,angle=90.),contact(83,y=.5,kn=0.)):
            self.assertFalse(meeting(self.own,other))
            self.assertEqual(self.order(other).reason,'closing_intercept')
        self.assertTrue(meeting(self.own,replace(approaching,pos=ANCHOR+XY(.93,.08))))
        self.assertFalse(meeting(self.own,replace(approaching,pos=ANCHOR+XY(.93,-.08))))

    def test_three_destroyed_racks_or_operator_click_do_not_complete_a_volley(self):
        fired=self.racks[0]
        damaged=[replace(r,state=DESTROYED,hp=0.) if r.key!=fired.key
                 else replace(r,state=RELOAD) for r in self.racks]
        self.book.submitted(2.,[fired.key],9)
        self.assertFalse(self.book.observe(2.2,damaged).ram)
        self.book.observe(3.,self.racks)
        self.book.submitted(3.,[fired.key],9)
        self.book.interrupt()
        self.assertFalse(self.book.observe(3.1,damaged).spent)

    def test_returning_target_replaces_the_prior_turn_estimate(self):
        self.assertEqual(self.order(contact(42,0.,1.,angle=0.)).reason,'closing_intercept')
        fresh=self.order(contact(42,0.,3.,angle=180.),t=6.)
        self.assertEqual(fresh.target.id,42)
        self.assertEqual(fresh.reason,'incoming_launcher_available')

    def test_turning_target_integral_is_continuous(self):
        q=replace(contact(),turn=2.)
        self.assertEqual(q.at(0.),q.pos)
        self.assertAlmostEqual(q.at(1.).x,q.pos.x-.001406,places=5)
        self.assertAlmostEqual(q.at(3.).north,q.pos.north-.24125,places=4)
        self.assertEqual(intercept(XY(2.,0.),XY(-.1,0.),.1),10.)
        self.assertIsNone(intercept(XY(1.,1.),XY(.2,0.),.1))

    def test_starting_reload_approach_without_ram(self):
        book=ledger(self.kit)
        reloading=tuple(replace(r,state=RELOAD) for r in self.racks)
        a=book.observe(0.,reloading)
        self.assertFalse(a.ram)
        incoming=contact(7,.9,3.)
        order=choose(self.policy,self.own,[contact(9,0.,-.4),incoming],book,reloading)
        self.assertEqual((order.phase,order.target.id),('approach',7))
        self.assertFalse(book.observe(1.,self.racks).ram)
        self.assertFalse(book.observe(3.,reloading).ram)
        self.assertFalse(book.snapshot().spent)

    def test_four_receipts_unlock_intercept_but_reloading_stays_reversible(self):
        astern=contact(99,-.33,-.42)
        ahead=contact(101,.9,1.)
        other=contact(102,-.9,1.8)
        small=contact(88,0.,-.22,kind='Destroyer',pid=KLEBER)
        for n,idx in enumerate((3,1,2)):
            state=self.fire(self.racks[idx].key,2.+n)
            self.assertFalse(state.ram)
            if n==1:
                order=self.order(astern,ahead,other,small,t=3.5)
                self.assertEqual((order.target.id,order.side),(102,PORT))
        last=self.order(astern,t=4.8)
        self.assertEqual((last.phase,last.target.id,last.side),('pass',99,PORT))
        state=self.fire(self.racks[0].key,5.)
        self.assertTrue(state.ram)
        self.assertEqual(len(state.spent),4)
        order=self.order(astern,ahead,other,small,t=5.24)
        self.assertEqual(order.phase,'ram')
        self.assertIn(order.target.id,(101,102))
        self.assertEqual(self.order(replace(astern,kind='AirCarrier'),small,ahead,t=5.25).target.id,101)
        self.assertEqual(self.order(replace(astern,kind='Cruiser'),small,t=5.26).target.id,99)
        self.assertIsNone(self.order(small,t=5.27).target)
        self.racks=tuple(replace(m,state=READY) if m.side==PORT else m for m in self.racks)
        active=self.book.observe(86.,self.racks)
        self.assertFalse(active.ram)
        self.assertEqual(active.generation,1)
        order=self.order(astern,other,t=86.)
        self.assertEqual((order.phase,order.target.id,order.side),('pass',102,PORT))
        events=self.book.drain()
        self.assertEqual(sum(e['kind']=='knife_reload_confirmed' for e in events),4)
        self.assertEqual(sum(e['kind']=='knife_all_spent' for e in events),1)
        self.assertEqual(self.book.drain(),[])

    def test_ambiguous_dead_disabled_and_stale_are_not_launch_receipts(self):
        a,b=[r for r in self.racks if r.side==1]
        with self.assertRaises(ValueError):self.book.submitted(2.,[a.key,self.racks[0].key],9)
        self.book.submitted(2.,[a.key,b.key],9)
        with self.assertRaises(ValueError):self.book.submitted(2.,[b.key],9)
        reloading=tuple(replace(x,state=RELOAD) if x.side==1 else x for x in self.racks)
        for t,rows in [(1.,reloading),(2.,reloading[:3]),(2.05,self.racks)]:
            self.assertFalse(self.book.observe(t,rows).spent)
        self.assertFalse(self.book.observe(2.1,reloading).spent)
        self.assertFalse(self.book.snapshot().pending)
        self.book.observe(3.,self.racks)
        self.book.submitted(3.,[a.key],9)
        self.assertFalse(self.book.observe(5.,reloading).spent)
        self.assertFalse(self.book.snapshot().pending)
        self.assertFalse(self.book.observe(6.,tuple(replace(x,state=WORK,status=1) for x in self.racks)).ram)
        self.assertFalse(self.book.observe(7.,tuple(replace(x,state=DESTROYED,hp=0.) for x in self.racks)).ram)

    def test_short_history_does_not_survive_invisibility(self):
        q=contact()
        history=ContactHistory()
        for n in range(12):
            v=replace(q,pos=q.at(n*.05),velocity=XY(0.,0.),tracked=False)
            target=history.update(n*.05,[v])[0]
        self.assertTrue(target.tracked)
        self.assertAlmostEqual(target.velocity.north,q.velocity.north)
        history.update(.65,[])
        self.assertFalse(history.update(.7,[v])[0].tracked)

    def test_plateau_does_not_advance_the_fix_epoch_at_either_frame_rate(self):
        q=contact(kn=32.)
        for hz in (25,65,144):
            history=ContactHistory()
            for i in range(3*hz):
                t=i/hz
                last=int(t*1.25)*.8
                item=replace(q,pos=q.at(last),tracked=False,velocity=XY(0.,0.))
                v=history.update(t,[item])[0]
                if t>1.72:
                    self.assertTrue(v.tracked)
                    self.assertAlmostEqual(v.velocity.norm()/KNOT,32.,delta=.2)
                    self.assertLess((q.at(t)-v.pos).norm(),.003)
            for i in range(hz):
                final=history.update(3.+i/hz,[item])[0]
            self.assertFalse(final.tracked)

    def test_a_held_marker_cannot_move_a_ship_that_navigation_measured_stopped(self):
        h=ContactHistory(navigation=True)
        q=contact()
        h.update(1.,[q])
        h.update(1.5,[replace(q,pos=q.at(1.))])
        still=replace(q,pos=q.at(1.),velocity=XY(0.,0.))
        self.assertEqual(h.update(2.,[still])[0].velocity.norm(),0.)
        self.assertFalse(h.update(2.5,[replace(q,tracked=False)])[0].tracked)


class ReleaseTests(TestCase):
    def test_mirrored_volley_and_no_single_side_reuse(self):
        for pid in KLEBER_FAMILY:
            model,kit,own=boat(pid)
            for side in (-1,1):
                states={}
                q=contact(x=.93*side)
                for count in (2,1):
                    a=aim(kit,model,own,q,side,states)
                    self.assertTrue(a.fire,a)
                    self.assertEqual((len(a.keys),a.coverage),(count,3))
                    self.assertTrue(all(next(r.side for r in kit.weapons if r.key==k)==side for k in a.keys))
                    states[a.keys[-1]]=RELOAD
                self.assertFalse(aim(kit,model,own,q,side,states).fire)
                self.assertFalse(aim(kit,model,own,q,-side).fire)

    def test_ocean_holdout_excludes_pursuit_even_after_past_confirmed_hits(self):
        cases=json.loads((Path(__file__).parent/'fixtures/dd-starboard-receipts.json').read_bytes())
        seen={}
        for row in cases:
            seen[row['case']]=[]
            for e in row['events']:
                current=MotionState(20.,20.,**e['motion'])
                q=e['contact']
                contact=Target(77,row['target'],'Destroyer',ANCHOR+XY(*q['relative']),
                               XY(*q['velocity']),q['yaw'],*size(row['target']),q['turn'],True)
                eligible=meeting(current,contact)
                self.assertEqual(eligible,not row['chase'])
                seen[row['case']].append(eligible)
        self.assertEqual(seen,{'H':[False,False],'I':[True,True],'J':[False,False]})

    def test_must_be_armed_tracked_and_in_range(self):
        model,kit,own=boat()
        for q in (contact(y=2.001),contact(y=-.1),contact(kn=0.),contact(angle=0.),contact(x=.02,y=.1),
                  replace(contact(),tracked=False)):
            self.assertFalse(aim(kit,model,own,q,1).fire)
        self.assertEqual(aim(kit,model,own,contact(),1,lock=False).reason,'acquire_lock')
        self.assertEqual(aim(kit,model,own,contact(),1,selected=False).reason,'select_torpedoes')
        self.assertEqual(aim(kit,model,own,contact(y=4.8),1,selected=False).reason,'approach')

    def test_zero_fire_on_island_or_ally_in_future_cone(self):
        model,kit,own=boat()
        water=sea()
        water.field.field[:,203:205]=0.
        self.assertEqual(aim(kit,model,own,contact(),1,water=water).reason,'blocked_terrain')
        self.assertFalse(aim(kit,model,own,contact(),1,water=water,selected=False).fire)
        # The ally crosses beyond the intended impact, not at the current position.
        self.assertFalse(path_clear(sea(),ANCHOR,90.,.35,1.,.16,[(XY(22.,21.),XY(0.,-.08),.15)],.78,8.))
        self.assertTrue(path_clear(sea(),ANCHOR,90.,.35,1.,.16,[(XY(22.,21.),XY(0.,.08),.15)],.78,8.))

    def test_real_marceau_deck_bound_by_installation_not_list_order(self):
        r=json.loads((Path(__file__).parent/'fixtures/dd-marceau-ocean.json').read_bytes())
        kit=archived_marceau()
        own=r['poses'][str(r['self'])]
        raw=[dict(position=dict(x=m['pos'][0],z=m['pos'][1]),currentHP=m['hp']) for m in r['modules']]
        def extract():
            return read_racks(kit,r['self'],XY(*own['pos'])*.03,degrees(own['yaw']),
                              r['ammo'],list(reversed(raw)),r['tubes'])
        heading,racks=extract()
        self.assertEqual([m.side for m in racks],[-1,1,-1,1])
        self.assertLess(abs(difference(heading,degrees(own['yaw']))),1.)
        r['tubes'][0]['x']+=1
        with self.assertRaises(ValueError):extract()

    def test_ship_specific_ammo_speed_and_signals(self):
        with self.assertRaises(ValueError):knife_kit(MARCEAU,[],[])
        a=archived_marceau()
        b=knife_kit(KLEBER,[],[])
        self.assertNotEqual(a.ammo,b.ammo)
        self.assertAlmostEqual(b.speed/a.speed,75./60.)
        self.assertGreater(knife_kit(KLEBER,[],['TorpedoSpeed']).speed,b.speed)
        self.assertEqual(b.weapons[1].sector,(18,156))
        self.assertEqual(a.weapons[1].sector,(20,155))
