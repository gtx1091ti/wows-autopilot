"""Same ship positions, different health/armament and projected shot opportunities."""
from dataclasses import replace
from unittest import TestCase

from tests.test_knife_duty import (ANCHOR, FULL, OBJECTIVE, boat, contact, ledger, mounts,
                                   sea, KLEBER, MARCEAU, archived_marceau)
from wows_autopilot.fleet_motion import hull_capsule
from wows_autopilot.knife_damage import Flight, conditional_damage, estimate, hull_profile, maneuver_room
from wows_autopilot.knife_fire import _window, _parallax, plan_release, timing, tube_pattern
from wows_autopilot.knife_geometry import KNOT, XY, centre, difference, unit, contact_ray
from wows_autopilot.knife_maneuver import CrossingPlanner, Program, _reflected, trajectory
from wows_autopilot.knife_navigation import steer, turn_timing
from wows_autopilot.knife_pass import opportunities
from wows_autopilot.knife_policy import PassPolicy, Order, RELOAD, DESTROYED

YAMATO=4276041424


class OpportunityTests(TestCase):
    def setUp(self):
        self.model,self.kit,self.own=boat(KLEBER)
        self.pose=self.model.advance(self.own,FULL,.2)
        self.racks=mounts(self.kit)
        self.book=ledger(self.kit)
        self.loaded=self.book.observe(1.,self.racks)
        self.radius=sum(hull_capsule(KLEBER))
        self.water=sea()
        self.aft=replace(contact(14,-1.2,-.4,kn=25.,angle=0.),hp=900.,max_hp=72000.)
        self.forward=replace(contact(13,.95,4.,kn=25.),hp=72000.,max_hp=72000.)

    def route(self,*ships):
        policy=PassPolicy()
        policy.configure_water(self.water,self.radius,.74,self.kit)
        return policy.choose(self.own,self.own.speed_knots*KNOT,ships,self.loaded,
            self.racks,OBJECTIVE,1.,width=40.,height=40.,
            turn_timing=turn_timing(self.model,self.own,FULL))

    def offers(self,target,inventory=None,friends=()):
        return opportunities(self.kit,self.pose,[target],inventory or self.loaded,
                             self.racks,self.water,friends,1.,self.forward.id)

    def test_measured_kleber_rails_run_clockwise_first_on_either_bank(self):
        # First / third torpedo direction relative to the bore in Greece
        # stayed positive / negative on the port bank too. Lane number
        # also selects the release time and transverse rail position.
        for rack in self.racks:
            offsets=[tube_pattern(self.kit,rack,i) for i in range(3)]
            for (angle,offset),expected in zip(offsets,[(1.2,.007),(0.,-.0005),(-1.2,-.008)]):
                self.assertAlmostEqual(angle,expected[0])
                self.assertAlmostEqual(offset,expected[1])
            times=[timing(self.kit,rack,i)[0] for i in range(3)]
            self.assertLess(times[0],times[1])
            self.assertLess(times[1],times[2])
        # No observations of this other munition on both sides yet.
        other=archived_marceau()
        for rack in mounts(other):
            angle,shift=tube_pattern(other,rack,0)
            self.assertAlmostEqual(angle,rack.side*rack.fan[0]/3.)
            self.assertAlmostEqual(shift,rack.side*.007)

    def test_closing_pair_uses_a_complete_lethal_pattern_before_losing_the_arc(self):
        # 15_NE_NORTH projection 2280, translated to a test grid. Both
        # tubes see all three rails on the nominal waterline, but only
        # one rail has the full rectangular uncertainty allowance.
        from types import SimpleNamespace as NS
        from unittest.mock import patch
        from wows_autopilot.knife_fire import _ready_pattern_covers_hp
        own=replace(self.own,heading_deg=329.25987,speed_knots=55.07435,
                    engine_power=5.90029,course_slip_deg=-.00177)
        q=replace(contact(16,pid=MARCEAU,kind='Destroyer'),
                  pos=ANCHOR+XY(-.20908204,1.68650857),
                  velocity=XY(.06552355,-.12682373),heading=152.75392,
                  hp=21900.,max_hp=21900.)
        angles={'HP_FGT_2':9.8588897,'HP_FGT_4':8.6470468}
        tubes=[replace(r,yaw=angles[r.key]) for r in self.racks if r.side==1]
        velocity=XY(-.07555,.12704)
        def at(t):
            p=ANCHOR+velocity*t
            return replace(own,x=p.x,north=p.north)
        forecast=NS(course=lambda t:NS(at=at))
        def solve(lock,water,bank=tubes):
            return plan_release(self.kit,own,self.model,FULL,q,1,bank,10.227025,water,[],
                lock=lock,selected=True,forecast=forecast,angular=True,convergence=1.5491267)
        with patch('wows_autopilot.knife_fire._ready_pattern_covers_hp',return_value=False):
            self.assertEqual(solve(True,self.water).reason,'closing_for_more_lanes')
        self.assertTrue(solve(True,self.water).fire)
        self.assertFalse(solve(False,self.water).fire)
        self.assertFalse(solve(True,self.water,[replace(tubes[0],aligned=False),tubes[1]]).fire)
        self.assertFalse(_ready_pattern_covers_hp(self.kit,own,q,tubes,None))
        self.assertFalse(_ready_pattern_covers_hp(self.kit,own,replace(q,hp=50000.,max_hp=50000.),
                                                 tubes,forecast))
        self.assertFalse(_ready_pattern_covers_hp(self.kit,own,q,[tubes[0],replace(tubes[1],yaw=90.)],forecast))
        blocked=sea()
        blocked.field.field[:]=-1.
        self.assertFalse(solve(True,blocked).fire)

    def test_chase_can_improve_after_closest_approach_but_must_have_a_clear_fan(self):
        # Greece, closed-loop replay at f395. The target is only 1.66 km
        # away but the stern chase would give it over 16 s to manoeuvre.
        own=replace(self.own,x=23.24278,north=17.02088,heading_deg=237.34813,
                    speed_knots=50.51558,rudder_fraction=-.1523,yaw_rate_deg_s=2.3965,
                    course_slip_deg=-4.9938,engine_cruising=True)
        q=replace(contact(7,pid=4178491216,kind='Cruiser'),pos=XY(21.59595,17.19239),
                  heading=265.8406,velocity=XY(-.097515,-.006202),turn=-.16785)
        cmd=replace(FULL,rudder=-1)
        pose=self.model.advance(own,cmd,.2)
        bearing,flight=contact_ray(q,centre(pose),.78,self.kit.speed)
        self.assertGreater(flight,16.)
        available=[r for r in self.racks if r.side==1]
        offsets=_parallax(available,bearing,own.heading_deg,1.6756)
        win=_window(self.kit,available,pose,q,offsets,bearing)
        self.assertEqual(win.coverage,1)
        cam=bearing+win.centreline
        tubes=[replace(r,yaw=cam+b) for r,b in zip(available,offsets)]
        def decide(water):
            return plan_release(self.kit,own,self.model,cmd,q,1,tubes,cam,water,[],
                                lock=True,selected=True,convergence=1.6756,pursuit=True)
        self.assertEqual(decide(self.water).reason,'closing_for_more_lanes')
        # Keep today's firing line, but put land across every later one.
        from unittest.mock import Mock
        blocked=Mock()
        blocked.clear.side_effect=lambda start,end,*a,**kw: start.x>23.1
        self.assertTrue(decide(blocked).fire)
        blocked.clear.side_effect=lambda *a,**kw: False
        self.assertFalse(decide(blocked).fire)

    def test_last_tube_can_open_during_a_turn_without_forcing_a_follow_up(self):
        # One starboard mount is left. This is the f384 fork of the Greece
        # recording, with the other contacts removed for the first test.
        own=replace(self.own,x=23.36987,north=16.65502,heading_deg=307.38341,
                    speed_knots=48.0384,rudder_fraction=.39126,yaw_rate_deg_s=3.95875,
                    course_slip_deg=9.4285)
        q=replace(contact(7,kind='Cruiser',pid=4178491216),pos=XY(22.18928,17.22539),
                  velocity=XY(-.088686,-.004376),heading=266.99,turn=-.19497,
                  hp=34729.,max_hp=55400.)
        tubes=tuple(replace(r,state=r.state if r.key=='HP_FGT_4' else RELOAD,
                            yaw=325.38,aligned=False) for r in self.racks)
        live=frozenset(r.key for r in tubes if r.ready)
        book=replace(self.loaded,ready=live,spent=self.loaded.ready-live)
        def pick(state=book,others=(),water=None):
            contacts=[q,*others]
            traffic=[(v.id,v.pos,v.velocity,sum(hull_capsule(v.parameter)),False) for v in contacts]
            return CrossingPlanner().choose(self.kit,self.model,own,FULL,q,contacts,tubes,
                                             state,water or self.water,traffic,self.radius,10.)
        plan=pick()
        self.assertLess(plan.first.rudder,0)
        self.assertEqual(plan.windows[0][1:4],(1,'HP_FGT_4',3))
        self.assertFalse(book.ram)
        self.assertIsNone(pick(replace(book,pending=tuple(live))))
        # An earlier valuable head-on pass on our usable side wins.
        front=replace(contact(8,kn=25.,angle=own.heading_deg+180.,pid=YAMATO),
                      pos=centre(own)+unit(own.heading_deg)*2.9+unit(own.heading_deg+90.)*.95,
                      hp=97200.,max_hp=97200.)
        self.assertIsNone(pick(others=[front]))
        blocked=sea()
        blocked.field.field[228:238,216:227]=-1.
        self.assertIsNone(pick(water=blocked))
        # A plausible but unconfirmed finish only affects a discretionary
        # turn. It is not a kill, an actual hit, or a live fire veto.
        other=replace(front,pos=XY(18.,7.))
        flight=Flight(q.id,q.parameter,13.,q.at(3.),0.,('centre',)*3,40000.,49000.,0.,.01)
        pending=replace(book,flights=(flight,))
        self.assertFalse(pending.covered(q,10.))
        self.assertIsNone(pick(pending,[other]))
        self.assertIsNotNone(pick(pending))
        for invalid in (replace(flight,contact=flight.contact+XY(1.,1.)),
                        replace(flight,until=10.),replace(flight,parameter=YAMATO)):
            self.assertIsNotNone(pick(replace(book,flights=(invalid,)),[other]))

    def test_last_fan_review_reports_what_blocked_it_without_narrowing_the_guard(self):
        from wows_autopilot.knife_fire import _path_blocker, path_clear
        from unittest.mock import Mock
        water=Mock()
        base=(water,ANCHOR,0.,6.35,3.2,self.kit.speed)
        def audit(reason,friends=()):
            args=(*base,friends,.78,self.kit.reach)
            self.assertEqual(_path_blocker(*args,narrow=2.15),reason)
            self.assertEqual(path_clear(*args),reason is None)
        # Shore only interferes with the widest still-possible spread.
        water.clear.side_effect=lambda *a,fan: fan<.05
        audit('wide_fan_terrain')
        water.clear.side_effect=lambda *a,fan: False
        audit('fan_terrain')
        water.clear.side_effect=lambda *a,fan: True
        audit('ally_in_fan',[(ANCHOR+XY(0.,4.),XY(0.,0.),.1)])
        audit(None)

    def test_cheap_aft_finish_does_not_require_a_course_reversal(self):
        for sign in (-1,1):
            aft=replace(self.aft,pos=ANCHOR+XY(sign*1.2,-.4))
            forward=replace(self.forward,pos=ANCHOR+XY(-sign*.95,4.))
            self.assertEqual(self.route(aft,forward).target.id,forward.id)
            offer,=self.offers(aft)
            self.assertEqual((offer.target.id,offer.side,offer.mounts),(aft.id,sign,1))
            self.assertLessEqual(offer.useful_damage,900.)
            full=replace(aft,hp=72000.)
            self.assertEqual(self.route(full,forward).target.id,aft.id)
            self.assertEqual(self.offers(full)[0].mounts,2)
            self.assertEqual(self.route(aft).target.id,aft.id)

    def test_after_head_on_pass_one_km_astern_costs_more_than_four_km_ahead(self):
        # Both targets are going south. The one in the prior test is
        # travelling north in parallel, an entirely different return cost.
        for sign in (-1,1):
            front=replace(self.forward,pos=ANCHOR+XY(sign*.95,(16.-.95**2)**.5))
            behind=replace(self.aft,pos=ANCHOR+XY(-sign*.3,-.91**.5),
                           heading=180.,velocity=unit(180.)*(25.*KNOT))
            for previous in (behind,replace(behind,hp=72000.)):
                self.assertEqual(self.route(previous,front).target.id,front.id)
                self.assertFalse(self.offers(previous))
                self.assertEqual(self.route(previous).target.id,previous.id)
                side=next(r for r in self.racks if r.side==sign)
                inv=replace(self.loaded,ready=frozenset((side.key,)))
                self.assertFalse(self.offers(previous,inv))

    def test_aft_needs_a_real_gate_and_projection(self):
        cam=270.
        for _ in range(8):
            racks=mounts(self.kit,cam=cam)
            sol=plan_release(self.kit,self.own,self.model,FULL,self.aft,-1,racks,
                cam,self.water,(),lock=True,selected=True,angular=True,convergence=1.177)
            if sol.fire:
                break
            cam=sol.yaw
        self.assertTrue(sol.fire,sol)
        for locked,aligned,side in ((False,True,-1),(True,False,-1),(True,True,1)):
            rows=mounts(self.kit,cam=cam,aligned=aligned)
            self.assertFalse(plan_release(self.kit,self.own,self.model,FULL,self.aft,
                side,rows,cam,self.water,(),lock=locked,selected=True,angular=True).fire)
        self.assertFalse(self.offers(self.aft,replace(self.loaded,
            ready=frozenset(r.key for r in self.racks if r.side==1))))
        self.assertFalse(self.offers(replace(self.aft,tracked=False)))
        self.assertFalse(self.offers(self.aft,friends=[(ANCHOR+XY(-.65,0.),XY(0.,0.),.13)]))
        self.water.field.field[:,193:195]=0.
        self.assertFalse(self.offers(self.aft))

    def test_only_the_confirmed_rack_reserves_damage_and_a_miss_reopens_it(self):
        q=self.aft
        tubes=[r for r in self.racks if r.side==-1]
        ray=contact_ray(q,centre(self.pose),.78,self.kit.speed)[0]
        offsets=_parallax(tubes,ray,self.pose.heading_deg,1.5)
        window=_window(self.kit,tubes,self.pose,q,offsets,ray)
        shots={r.key:estimate(self.kit,r,self.pose,q,ray+offset,1.)
               for r,offset in zip(tubes,offsets)}
        # Only the rear rack gets a useful estimate. Do not credit both.
        shots[tubes[0].key]=None
        self.assertEqual(window.coverage,3)
        self.book.submitted(1.,shots.keys(),q.id,estimates=shots)
        self.assertFalse(self.book.snapshot().covered(q,1.))
        racks=tuple(replace(r,state=RELOAD) if r.key==tubes[1].key else r for r in self.racks)
        inventory=self.book.observe(1.24,racks)
        target=replace(q,pos=q.at(.24))
        self.assertTrue(inventory.covered(target,1.24))
        self.assertEqual(len(inventory.flights),1)
        self.assertFalse(inventory.covered(replace(target,id=99),1.24))
        self.assertFalse(inventory.covered(replace(target,hp=72000.),1.24))
        self.assertFalse(inventory.covered(target,inventory.flights[0].until))
        self.book.reconcile(1.24,[replace(target,velocity=unit(90.)*.14)])
        self.assertFalse(self.book.snapshot().covered(target,1.24))
        self.assertIn(tubes[0].key,self.book.snapshot().ready)
        self.assertFalse(self.book.snapshot().ram)

    def test_hull_compartments_and_card_damage_are_not_interchangeable(self):
        q=replace(contact(12,pid=YAMATO),hp=97200.,max_hp=97200.)
        self.assertEqual(self.kit.nominal_damage,18400)
        first,bow,second,stern=conditional_damage(self.kit,q,('centre','Bow','Bow','St'))
        self.assertEqual(first[0],7740.)
        self.assertGreater(bow[0],first[0])
        self.assertLess(second[0],bow[0])
        self.assertGreater(stern[0],second[0])
        self.assertLess(conditional_damage(self.kit,replace(q,hp=3000.),['Bow'])[0][0],second[0])
        self.assertEqual(hull_profile(3445503824)[1],hull_profile(KLEBER)[1])
        self.assertGreater(maneuver_room(q,8.),maneuver_room(q,3.))
        self.assertLess(conditional_damage(archived_marceau(),q,['centre'])[0][0],first[0])
        self.assertEqual(conditional_damage(self.kit,replace(q,parameter=-1),['centre'])[0][0],0.)

    def test_drag_and_reversal_are_choices_not_an_automatic_two_side_script(self):
        for sign in (-1,1):
            q=replace(contact(22,sign*1.,3.5,kn=25.,pid=YAMATO),hp=97200.,max_hp=97200.)
            traffic=[(q.id,q.pos,q.velocity,sum(hull_capsule(q.parameter)),False)]
            def plan(target,inv,others=()):
                return CrossingPlanner().choose(self.kit,self.model,self.own,FULL,target,
                    [target,*others],self.racks,inv,self.water,traffic,self.radius,1.)
            m=plan(q,self.loaded)
            self.assertIsNotNone(m)
            self.assertLess(m.first.telegraph,4)
            self.assertGreater(m.first.rudder*sign,0)
            self.assertGreater(min(p.speed_knots for p in m.positions),0.)
            reverse=m.program.command(m.program.reverse_at)
            self.assertEqual(reverse.telegraph,4)
            self.assertLess(reverse.rudder*sign,0)
            self.assertEqual([slot[1]for slot in m.windows],[-sign,-sign,sign,sign])
            self.assertIsNone(plan(replace(q,hp=8000.),self.loaded))
            active=CrossingPlanner()
            self.assertIsNotNone(active.choose(self.kit,self.model,self.own,FULL,q,[q],self.racks,
                self.loaded,self.water,traffic,self.radius,0.))
            damaged=replace(q,pos=q.at(.5),hp=8000.)
            self.assertIsNone(active.choose(self.kit,self.model,self.own,FULL,damaged,[damaged],self.racks,
                self.loaded,self.water,traffic,self.radius,.5))
            self.assertIsNone(active.active)
            self.assertIsNone(plan(q,replace(self.loaded,ready=frozenset(
                r.key for r in self.racks if r.side==sign))))
            self.assertIsNone(plan(q,self.loaded,[replace(self.forward,pos=ANCHOR+XY(-sign*.8,5.))]))
            # An ally that would cross the projected hull vetoes the plan.
            point=centre(m.positions[8])
            order=Order('pass',q,-sign,q.pos,'test')
            cmd,_,guard=steer(self.model,self.own,FULL,0.,order,self.water,
                    [(65,point,XY(0.,0.),.15,True)],(),self.radius,waypoint=q.pos,maneuver=m)
            self.assertNotEqual(guard,'advance')

    def test_reusing_the_mirrored_hull_does_not_mirror_traffic_or_change_motion(self):
        own=replace(self.own,heading_deg=173.,x=3.4,north=15.)
        program=Program(-2,0,8.5,24.)
        original=trajectory(self.model,own,FULL,program,steps=48)
        mirror=trajectory(self.model,own,FULL,replace(program,helm=2),steps=48)
        for left,right in zip(_reflected(original,own),mirror):
            self.assertLess((centre(left)-centre(right)).norm(),1.e-9)
            self.assertLess(abs(difference(left.heading_deg,right.heading_deg)),1.e-9)
            self.assertAlmostEqual(left.speed_knots,right.speed_knots)
            self.assertAlmostEqual(left.rudder_fraction,right.rudder_fraction)
            self.assertAlmostEqual(left.course_slip_deg,right.course_slip_deg)
            self.assertAlmostEqual(left.yaw_rate_deg_s,right.yaw_rate_deg_s)

    def test_neither_damage_nor_a_broken_rack_counts_as_a_complete_launch(self):
        self.book.submitted(1.,[self.racks[0].key],14)
        result=self.book.observe(1.3,tuple(replace(r,state=DESTROYED,hp=0) for r in self.racks))
        self.assertFalse(result.ram)
        self.assertFalse(result.spent)
        self.assertFalse(result.flights)
