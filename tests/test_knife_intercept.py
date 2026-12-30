"""Approach timing, live course gates and target-independent safety. No OS input."""
from dataclasses import replace
from math import sqrt
from unittest import TestCase

from tests.test_knife_duty import ANCHOR, FULL, OBJECTIVE, boat, contact, ledger, mounts, sea
from wows_autopilot.control_rollout import Controls
from wows_autopilot.fleet_motion import hull_capsule
from wows_autopilot.knife_fire import plan_release
from wows_autopilot.knife_geometry import XY, KNOT, centre, difference, nominal_ray
from wows_autopilot.knife_navigation import (AdvanceLine, continuing_contact, desired_bow,
                                               final_pass_offset, remaining_bank_course, turn_timing)
from wows_autopilot.knife_policy import PassPolicy, intercept, Inventory, Order
from wows_autopilot.ship_identity import KLEBER, MARCEAU


class InterceptTests(TestCase):
    def setUp(self):
        self.model,self.kit,self.own=boat(KLEBER)
        self.speed=self.model.parameters.propulsion.max_forward*KNOT
        self.racks=mounts(self.kit)
        self.book=ledger(self.kit)
        self.loaded=self.book.observe(1.,self.racks)
        self.spent=Inventory(frozenset(),self.loaded.ready,frozenset(),(),True,0,True)
        self.reload=replace(self.loaded,generation=1,discharged_once=True)
        self.sea=sea()
        self.line=AdvanceLine(ANCHOR,0.,40.,40.,.74)
        self.policy=PassPolicy()
        self.policy.configure_water(self.sea,sum(hull_capsule(KLEBER)),.74,self.kit)

    def choose(self,inv,*options,now=2.,own=None):
        return self.policy.choose(own or self.own,self.speed,options,inv,self.racks,
                                  OBJECTIVE,now,width=40.,height=40.,lane=self.line)

    def test_mirrored_available_bank_beats_the_nearest_wrong_side(self):
        for sign in (-1,1):
            usable=contact(88,sign*.91,3.2)
            closer=contact(99,-sign*.99,1.7)
            live=frozenset(r.key for r in self.racks if r.side==sign)
            inv=replace(self.loaded,ready=live,spent=self.loaded.ready-live)
            for targets in [(usable,closer),(closer,usable)]:
                self.policy.reset()
                args=dict(width=40.,height=40.,lane=self.line,
                          turn_timing=turn_timing(self.model,self.own,FULL))
                pick=self.policy.choose(self.own,self.speed,targets,inv,self.racks,OBJECTIVE,2.,**args)
                self.assertEqual((pick.target.id,pick.side,pick.phase),(88,sign,'pass'))
                self.assertLess(self.policy.audit['eta'],10.)
                self.assertLess(self.policy.audit['choices'][0][2],self.policy.audit['choices'][1][2])

    def test_forecast_tangent_does_not_displace_an_earlier_water_approach(self):
        # Greece f220, translated to the test grid. The local track is
        # usable even if continuation of the final pass runs into land.
        for shore in (0,90):
            for reverse in (False,True):
                self.policy.reset()
                water=sea()
                water.field.field[174:240,:shore]=-1.
                self.policy.configure_water(water,sum(hull_capsule(KLEBER)),.74,self.kit)
                own=replace(self.own,heading_deg=149.24,speed_knots=20.)
                near=replace(contact(22,-5.1746,-5.0186,300.,42.,'Cruiser',4178491216),
                             hp=55400.)
                remote=replace(contact(33,-15.62,2.86,20.,32.,'Destroyer',MARCEAU),
                               hp=9203.,turn=7.013)
                live=frozenset(r.key for r in self.racks if r.side==1)
                inv=replace(self.loaded,ready=live,spent=self.loaded.ready-live)
                tracks=(remote,near) if reverse else (near,remote)
                order=self.policy.choose(own,self.speed,tracks,inv,self.racks,OBJECTIVE,2.,
                    width=40.,height=40.,lane=self.line,turn_timing=turn_timing(self.model,own,FULL))
                audit=self.policy.audit
                self.assertEqual(audit.get('approachTarget'),near.id)
                self.assertEqual((order.phase,order.side,order.target),('search',None,None))
                self.assertTrue(water.clear(near.pos,order.aim,near.beam))
                self.assertLessEqual((order.aim-near.pos).norm(),16.*near.velocity.norm()+1.e-8)
                self.assertTrue(any(uid==remote.id and bank==1 for uid,bank,_ in audit['choices']))
                self.assertEqual(audit['rejected'].get('22'),'approach_only' if shore else None)

    def test_a_turn_includes_helm_response_and_lateral_slip(self):
        turn=turn_timing(self.model,self.own,FULL)
        a,b=turn(-1,86.),turn(1,86.)
        self.assertAlmostEqual(a[0],b[0])
        self.assertAlmostEqual(a[1],b[1])
        self.assertGreater(a[0],10.)
        self.assertLess(a[1],.74)
        rolling=replace(self.own,rudder_fraction=1.,yaw_rate_deg_s=7.)
        turn=turn_timing(self.model,rolling,Controls(4,2))
        self.assertGreater(turn(-1,60.)[0],turn(1,60.)[0])

    def test_same_initial_helm_does_not_make_two_destinations_the_same_leg(self):
        # A long turn for a small retreating contact can begin with the
        # same helm as an approach to a full-health cruiser on the other
        # side. No final firing tangent has been found for the cruiser yet.
        from wows_autopilot.knife_policy import _Candidate
        low=replace(contact(15,1.2,-.4,kn=25.,kind='Destroyer',pid=MARCEAU),hp=14811.)
        high=replace(contact(17,-7.,-2.,kind='Cruiser',pid=4178491216),hp=55400.)
        a=_Candidate(low,1,ANCHOR+XY(5.,-2.),135.,.9,68.,0.,84.,245.,True)
        b=_Candidate(high,None,ANCHOR+XY(-7.,-3.),245.,.9,87.,0.,92.,245.,routing_only=True)
        def rank(*choices):
            return self.policy._return_costs(choices,self.own,self.speed,.74)
        for pair in ((a,b),(b,a)):
            self.assertEqual(min(rank(*pair),key=_Candidate.rank).target.id,high.id)
        self.assertEqual(rank(a)[0].cost,a.cost)
        on_line=replace(a,aim=ANCHOR+XY(-3.5,-1.5))
        self.assertAlmostEqual(rank(on_line,b)[0].cost,a.cost)
        self.assertEqual(rank(replace(a,eta=0.,cost=0.),b)[0].cost,0.)
        # No reward for a second, more expensive approach to the same
        # ship that happens to diverge farther than the best route.
        detour=replace(b,cost=120.,aim=a.aim)
        self.assertAlmostEqual(rank(on_line,detour,b)[0].cost,a.cost)

    def test_a_close_departing_target_can_be_better_than_searching_the_edge(self):
        only=contact(4,-3.,-2.,angle=180.,kn=20.)
        for inv,phase in [(self.loaded,'pass'),(self.spent,'ram'),(self.reload,'pass')]:
            q=self.choose(inv,only)
            self.assertEqual((q.phase,q.target.id),(phase,only.id))
            self.assertIsNotNone(q.course)
            self.assertNotEqual(q.aim,OBJECTIVE)
            self.assertGreater(self.policy.audit['eta'],10.)
            self.assertLess(self.policy.audit['eta'],150.)
            self.assertFalse(plan_release(self.kit,self.own,self.model,FULL,only,q.side,
                self.racks,0.,self.sea,[],lock=True,selected=True,pursuit=True).fire)

    def test_gate_and_centre_times_are_different(self):
        self.assertAlmostEqual(intercept(XY(0.,7.),XY(0.,-.1),.15,2.),20.)
        self.assertAlmostEqual(intercept(XY(0.,7.),XY(0.,-.1),.15),28.)
        self.assertEqual(intercept(XY(.8,1.),XY(0.,.3),.1,2.),0.)
        self.assertIsNone(intercept(XY(0.,7.),XY(0.,.15),.15,2.))
        self.assertIsNone(intercept(XY(0.,7.),XY(.21,0.),.15))
        self.assertAlmostEqual(intercept(XY(0.,7.),XY(.1,0.),.15),7./sqrt(.15**2-.1**2))

    def test_nearby_astern_ship_does_not_steal_helm_when_spent_or_reloaded(self):
        for sign in (-1,1):
            aft=contact(1,sign*.35,-.61)
            forward=contact(2,-sign*.28,3.7)
            for inv,phase in [(self.loaded,'pass'),(self.spent,'ram'),(self.reload,'pass')]:
                q=self.choose(inv,aft,forward)
                self.assertEqual((q.phase,q.target.id),(phase,2))
                self.assertGreater(q.aim.north,ANCHOR.north)
            self.assertEqual(self.choose(self.spent,aft).target.id,aft.id)
            self.assertEqual(self.choose(self.reload,aft).reason,'rearmed_during_pursuit')

    def test_use_the_screen_on_course_before_the_cruiser_only_when_armed(self):
        local=contact(2,.92,3.1,kind='Cruiser',pid=4075730768)
        distant=contact(3,1.,21.)
        outbound=contact(4,0.,2.,angle=0.,kn=40.)
        screen=contact(6,.85,1.7,kind='Destroyer',pid=KLEBER)
        for inv in (self.loaded,self.spent,self.reload):
            q=self.choose(inv,distant,screen,outbound,local)
            self.assertEqual(q.target.id,local.id if inv.ram else screen.id)
            # Still closing on the slower ship. A remote head-on bow
            # must not take a nearer available pass out of consideration.
            q=self.choose(inv,distant,outbound,now=15.)
            self.assertEqual(q.target.id,outbound.id)

    def test_intercept_time_wins_even_when_nearer_hull_is_stationary(self):
        near=contact(3,0.,5.,kn=0.)
        closing=contact(4,.1,6.,kn=32.)
        for options in [(near,closing),(closing,near)]:
            self.policy.reset()
            self.assertEqual(self.choose(self.spent,*options).target.id,4)
        self.assertEqual(self.choose(self.spent,near).target.id,3)

    def test_a_slow_ship_already_in_the_path_cannot_be_confused_with_a_chase(self):
        slow=contact(7,0.,1.,angle=0.,kn=5.)
        self.assertEqual(self.choose(self.loaded,slow).reason,'closing_intercept')
        self.assertEqual(self.choose(self.spent,slow).target.id,7)
        self.assertLess(self.policy.audit['eta'],8.)
        incoming=contact(8,.15,1.5)
        self.assertEqual(self.choose(self.spent,slow,incoming).target.id,8)
        for other in [contact(7,1.4,1.,angle=0.,kn=5.),
                      contact(7,0.,1.,angle=0.,kn=48.)]:
            self.assertEqual(self.choose(self.spent,other).target.id,other.id)
        # An immediately trailing ship is inside the turning circle.
        # No converged tangent, so approach it without authorizing impact.
        inside=contact(7,0.,-.3,angle=0.,kn=5.)
        entry=self.choose(self.spent,inside)
        self.assertEqual((entry.phase,entry.target,entry.aim),('search',None,inside.pos))

    def test_a_beam_contact_can_be_reacquired_without_claiming_a_shot(self):
        # Two observed edge cases from the 36 kn pass perturbations.
        for heading,dx,dn,kn in [(355.3,-4.241,.001,49.),(296.2,-.604,.007,42.)]:
            own=replace(self.own,heading_deg=heading,speed_knots=kn)
            other=contact(44,dx,dn,kn=42.,angle=0.)
            for inv in (self.spent,self.reload):
                self.policy.reset()
                order=self.choose(inv,other,own=own)
                self.assertEqual(order.target.id,other.id)
                self.assertEqual(order.phase,'ram' if inv.ram else 'pass')
                self.assertFalse(plan_release(self.kit,own,self.model,FULL,other,order.side,
                    self.racks,0.,self.sea,[],lock=False,selected=True,pursuit=True).fire)

    def test_equal_time_first_pass_sets_up_second_bank_in_both_directions(self):
        for sign in (-1,1):
            first=contact(22,0.,4.)
            next_ship=contact(33,sign*1.7,8.)
            self.policy.reset()
            order=self.choose(self.loaded,first,next_ship)
            self.assertEqual((order.target.id,order.side),(22,-sign))
            # Do not flip the trained bank if the next ship disappears.
            self.assertEqual(self.choose(self.loaded,first,now=2.5).side,-sign)
            self.policy.reset()
            self.assertEqual(self.choose(self.loaded,next_ship,first).side,-sign)

    def test_a_reload_is_not_permission_to_track_backwards(self):
        for q in (contact(7,.96,-.25),contact(8,1.,1.42,angle=0.,kn=60.)):
            aim=plan_release(self.kit,self.own,self.model,FULL,q,1,self.racks,0.,
                             self.sea,[],lock=True,selected=True,pursuit=True)
            self.assertFalse(aim.fire)
            self.assertEqual(aim.reason,'contact_passed')
            self.assertIsNone(aim.yaw)

    def test_a_confirmed_sinking_does_not_keep_a_stale_route(self):
        target=contact(42,1.3,4.)
        self.assertEqual(self.choose(self.loaded,target).target.id,42)
        self.assertEqual(self.choose(self.loaded,now=2.5).reason,'forward_contact_gap')
        self.policy.retire(target.id)
        q=self.choose(self.loaded,now=2.6)
        self.assertEqual((q.target,q.aim),(None,OBJECTIVE))

    def test_faster_head_on_exit_tightens_but_preserves_both_traffic_radii(self):
        radius=sum(hull_capsule(KLEBER))
        for sign in (-1,1):
            slow=contact(22,sign*.8,5.,kn=22.)
            fast=contact(33,sign*.8,5.,kn=36.)
            minimum=radius+sum(hull_capsule(slow.parameter))+.14
            desired=minimum+.35*self.speed
            def offset(q):
                return final_pass_offset(self.model,KLEBER,q,0.,sign,desired,minimum)
            self.assertEqual(offset(slow),desired)
            self.assertGreaterEqual(offset(fast),minimum)
            self.assertLess(offset(fast),desired)

    def test_keep_a_reachable_diagonal_intercept_without_accepting_remote_flank(self):
        # Approaching our advance line from west of the spawn corridor.
        near=contact(1,-6.,9.,angle=141.,kn=30.)
        distant=contact(2,-18.,17.,angle=161.,kn=30.)
        self.assertFalse(self.line.encounter(ANCHOR,near,self.speed,2.))
        q=self.choose(self.loaded,near,distant)
        self.assertEqual(q.target.id,near.id)
        self.assertGreater(q.aim.north,ANCHOR.north)
        self.assertLess(self.policy.audit['eta']*self.speed,self.line.leg)

    def test_opportunistic_small_target_may_not_steer_the_ship(self):
        for sign in (-1,1):
            close=contact(5,sign*.94,2.1,kn=48.,kind='Destroyer',pid=MARCEAU)
            q=self.choose(self.loaded,close)
            self.assertEqual((q.reason,q.side),('opportunity_on_course',sign))
            self.assertEqual(q.aim,OBJECTIVE)
            self.assertAlmostEqual(desired_bow(self.own,q,q.aim,self.speed),0.)
            for other in (replace(close,pos=ANCHOR+XY(sign*3.2,2.1)),
                          replace(close,pos=ANCHOR+XY(sign*.94,7.))):
                self.assertEqual(self.choose(self.loaded,other).target.id,other.id)
            self.assertIsNone(self.choose(self.spent,close).target)

    def test_approaching_destroyer_does_not_pay_for_a_uturn_on_a_clearance_edge(self):
        # Tierra del Fuego 191-197. A marker oscillating across the
        # straight-pass threshold used to toggle X to the second hull.
        for sign in (-1,1):
            self.policy.reset()
            near=contact(7,0,2.21,180.,48.,'Destroyer',KLEBER)
            edge=self.policy.radius+near.length+.14
            far=contact(8,sign*.91,4.41,180.,42.,'Destroyer',MARCEAU)
            for i,delta in enumerate((.002,-.0005,.003,-.011,.001,-.005)):
                q=replace(near,pos=ANCHOR+XY(sign*(edge+delta),2.21-i*.12))
                order=self.choose(self.loaded,q,far,now=2.+.5*i)
                self.assertEqual((order.target.id,order.side),(7,sign))
                self.assertLess(self.policy.audit['choices'][0][2],6.)

    def test_empty_side_cannot_steal_a_direct_loaded_bank_pass(self):
        # A centreline approach is not a torpedo intercept. The target has
        # to enter the lead sector of the side which is still available.
        for side in (-1,1):
            self.policy.reset()
            live=frozenset(r.key for r in self.racks if r.side==side)
            inv=replace(self.loaded,ready=live,spent=self.loaded.ready-live)
            q=contact(71,side*.15,3.,180.,44.,'Destroyer',MARCEAU)
            order=self.choose(inv,q)
            self.assertEqual((order.phase,order.target.id,order.side),('pass',71,side))
            self.assertFalse(any(cid==71 and bank is None for cid,bank,cost in self.policy.audit['choices']))
            hd=remaining_bank_course(self.own,order,0.,self.kit,self.racks,inv,self.sea)
            ray,_=nominal_ray(q,ANCHOR,self.kit,self.sea)
            self.assertTrue(all(r.bears(difference(ray[0],hd))for r in self.racks if r.key in live))
            self.assertEqual(remaining_bank_course(self.own,order,0.,self.kit,self.racks,self.loaded,self.sea),0.)
            self.assertEqual(remaining_bank_course(self.own,replace(order,target=replace(q,
                pos=ANCHOR+XY(side*.5,-.9))),0.,self.kit,self.racks,inv,self.sea),0.)

    def test_guest_frame_156_requires_observed_motion_before_a_near_intercept(self):
        # Recorded enemy observations with the previously simulated straight route.
        line=AdvanceLine(XY(40.2,12.),0.,48.,48.,.74)
        for i,(x,y,bow) in enumerate([(41.2055,22.656,355.5226),(41.199,22.7356,356.3846)]):
            own=replace(self.own,x=x,north=y,heading_deg=bow,speed_knots=57.7)
            cruiser=replace(contact(17,kind='Cruiser',pid=4075730768),heading=181.76,
                            pos=XY(41.42,31.35-.07*i),velocity=XY(.012,-.15),turn=.24)
            dd=replace(contact(10,kind='Destroyer',pid=MARCEAU),heading=176.88,
                       pos=XY(40.898,26.275-.098*i),velocity=XY(.011,-.19),tracked=bool(i))
            policy=self.policy
            if i==0:
                # The small 40 km synthetic field is not this replay's actual map.
                policy.water=None
            q=policy.choose(own,.155,[dd,cruiser],self.loaded,self.racks,
                            line.ahead(centre(own),.155),i+1.,width=48.,height=48.,lane=line)
            self.assertEqual(q.target.id,17 if not i else 10)
            self.assertEqual(q.phase,'pass')
            self.assertGreater(q.aim.north,own.north)

    def test_island_cost_is_checked_before_commit_without_mutating_route(self):
        a=contact(7,0.,6.4,kn=0.)
        b=contact(8,3.2,6.,kn=0.)
        self.assertEqual(self.choose(self.spent,a,b).target.id,7)
        self.sea.field.field[151:180,162:211]=-1.
        self.policy.reset()
        self.assertIsNone(self.sea.cache)
        q=self.choose(self.spent,a,b)
        self.assertIsNone(self.sea.cache)
        self.assertEqual(q.target.id,8)
        self.assertGreater(self.sea.route_length(ANCHOR,a.pos,.14,.74,11.),6.4)
        self.assertIsNone(self.sea.route_length(ANCHOR,XY(20.,23.),.14,.74,11.))

    def test_a_clear_marker_is_not_a_clear_torpedo_intercept(self):
        nearer=contact(42,.83,1.34,angle=143,kn=32.)
        other=contact(53,-.85,2.8,kn=31.)
        self.assertEqual(self.choose(self.loaded,nearer,other).target.id,42)
        self.sea.field.field[194:198,206:209]=-1.
        self.assertTrue(self.sea.clear(ANCHOR,nearer.pos,.055))
        action=plan_release(self.kit,self.own,self.model,FULL,nearer,1,self.racks,
                            0.,self.sea,[],lock=True,selected=True)
        self.assertEqual(action.reason,'blocked_terrain')
        self.assertEqual(self.choose(self.loaded,nearer,other,now=2.5).target.id,53)

    def test_short_contact_requires_motion_into_hull_and_live_all_spent(self):
        q=contact(3,.04,.6,kn=25.)
        t=continuing_contact(self.model,self.own,FULL,KLEBER,q)
        self.assertIsNotNone(t)
        self.assertEqual(t[1],1)
        self.assertEqual(continuing_contact(self.model,self.own,FULL,KLEBER,
                                            contact(4,0.,.6,kn=25.))[1],0)
        self.assertIsNone(continuing_contact(self.model,self.own,FULL,KLEBER,
                                             replace(q,pos=ANCHOR+XY(1.,.6))))
        self.assertIsNone(continuing_contact(self.model,self.own,FULL,KLEBER,
                                             replace(q,pos=ANCHOR+XY(.04,-.6))))
        self.assertEqual(self.choose(self.spent,q).phase,'ram')
        calls=[]
        def due(r):
            calls.append(r.id)
            return t
        for active,expected in ((self.spent,'coast_to_contact'),(self.reload,'rearmed_during_pursuit')):
            order=self.policy.choose(self.own,.14,[q],active,self.racks,OBJECTIVE,3.,
                                     width=40,height=40,continuing_contact=due)
            self.assertEqual(order.reason,expected)
        self.assertEqual(calls,[3])

    def test_sweeping_bow_can_still_hit_while_centres_separate(self):
        # 36 kn opposing pass, 0.28 s receipt. The centres are opening
        # but crossing the target's stern is still feasible on this helm.
        s=replace(self.own,x=20.973727,north=24.517353,heading_deg=98.3106,
                  speed_knots=43.48856,rudder_fraction=1.,yaw_rate_deg_s=8.20826,
                  course_slip_deg=20.60803,engine_cruising=True)
        q=contact(33,x=1.22,y=4.287703,kn=36.)
        c=Controls(4,2)
        t,k=continuing_contact(self.model,s,c,KLEBER,q)
        self.assertEqual(k,c.rudder)
        self.assertLessEqual(t,1.)
        later=self.model.advance(s,c,t)
        self.assertGreater((q.at(t)-centre(later)).norm(),(q.pos-centre(s)).norm())

    def test_extra_turning_room_is_optional_in_a_narrow_channel(self):
        self.sea.field.field[:]=.42
        order=Order('search',None,None,OBJECTIVE,'seek_oncoming')
        p=self.sea.approach_waypoint(ANCHOR,order,.141,.74)
        self.assertEqual(p,OBJECTIVE)
        self.sea.field.field[:]=.2
        self.assertIsNone(self.sea.approach_waypoint(ANCHOR,order,.141,.74))
