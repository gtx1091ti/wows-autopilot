"""Offline regressions from 16_OC_BEES_TO_HONEY, co-op, 22 December."""
from dataclasses import replace
from unittest import TestCase

import numpy as np

from tests.test_knife_duty import ANCHOR, OBJECTIVE, boat, contact, ledger, mounts, sea
from wows_autopilot.control_rollout import Controls
from wows_autopilot.fleet_motion import hull_capsule
from wows_autopilot.knife_geometry import XY, centre
from wows_autopilot.knife_navigation import AdvanceLine, desired_bow, steer
from wows_autopilot.knife_observation import ContactHistory
from wows_autopilot.knife_policy import Order, PassPolicy
from wows_autopilot.ship_identity import KLEBER_FAMILY, KLEBER, MARCEAU


class CorridorTests(TestCase):
    def test_cost_and_helm_share_edges_in_curved_channel(self):
        # A 380 m wide half-channel is passable with 261 m required.
        # A 220 m grid's half-diagonal must not close the wet edges.
        start=XY(19.91,15.)
        goal=XY(19.91,25.)
        for width in (.38,.25):
            w=sea()
            x=np.arange(401)*.1
            n=40.-x
            mid=19.91+.44*np.clip(2.-abs(n-20.),0.,1.)
            w.field.field[:]=width-abs(x[None,:]-mid[:,None])
            self.assertFalse(w.clear(start,goal,.261))
            route=w.route_length(start,goal,.141,.74,40.)
            wp=w.transit(start,XY(0.,1.),goal,.141,.74)
            if width>.3:
                self.assertIsNotNone(route)
                self.assertGreater(wp.north,start.north)
                self.assertTrue(w.clear(start,wp,.261))
            else:
                self.assertIsNone(route)
                self.assertIsNone(wp)

    def test_just_spotted_opposite_course_across_map_does_not_own_helm(self):
        for pid in KLEBER_FAMILY:
            model,kit,own=boat(pid)
            line=AdvanceLine(XY(40.2,12.),0.,48.,48.,model.parameters.turning_radius_km)
            own=replace(own,x=40.55,north=17.17,heading_deg=4.)
            book=ledger(kit)
            racks=mounts(kit)
            inv=book.observe(1.,racks)
            policy=PassPolicy()
            remote=replace(contact(1),pos=XY(20.52,34.97),heading=176.8)
            close=replace(contact(2),pos=XY(41.,25.))
            def choose(*items):
                return policy.choose(own,.15,items,inv,racks,line.ahead(centre(own),.15),
                                     2.,width=48.,height=48.,lane=line)
            self.assertIsNone(choose(remote).target)
            self.assertEqual(choose(remote,close).target.id,2)
            self.assertNotEqual(choose(remote).aim,remote.pos)
            self.assertEqual(choose(remote).reason,'forward_contact_gap')

    def test_a_new_leg_is_visible_before_running_out_of_turning_room(self):
        line=AdvanceLine(XY(40.2,12.),0.,48.,48.,.74)
        self.assertEqual(line.ahead(line.start),XY(40.2,24.))
        self.assertEqual(line.ahead(XY(40.7,22.),.15),XY(40.2,36.))
        self.assertEqual(line.ahead(XY(38.,21.),.13),XY(40.2,36.))

    def test_plateau_does_not_transfer_the_pass_or_manufacture_visibility(self):
        from wows_autopilot.surface_course import SurfaceCourse
        history=ContactHistory(navigation=True)
        course=SurfaceCourse()
        for i,n in enumerate((25.57,25.46,25.351,25.351)):
            # The source is now the shared navigation course. A measured
            # zero from that estimator must not be reinterpreted by the role.
            v=course.observe(i*.51,40.93,n,180.)
            t=replace(contact(2),pos=XY(40.93,n),tracked=v is not None,
                      velocity=XY(*v) if v else XY(0.,0.))
            q,=history.update(i*.51,[t])
        self.assertLess(q.velocity.north,-.10)
        self.assertEqual(q.pos,t.pos)
        self.assertEqual(history.update(2.04,[]),())
        course.clear()
        self.assertIsNone(course.observe(2.55,40.93,n,180.))
        mark,=history.update(2.55,[replace(t,tracked=False,velocity=XY(0.,0.))])
        self.assertFalse(mark.tracked)
        self.assertEqual(mark.velocity.norm(),0.)

    def test_no_snap_back_to_acquisition_bearing_at_abreast(self):
        model,kit,own=boat(KLEBER)
        own=replace(own,heading_deg=17.)
        target=contact(10,x=.88,y=.09)
        order=Order('pass',target,1,target.pos,'test')
        self.assertEqual(desired_bow(own,order,target.pos,.14,0.),own.heading_deg)

    def test_full_turn_needs_a_way_to_release_through_half_helm(self):
        for sign in (-1,1):
            model,_,state=boat(KLEBER)
            own=replace(state,rudder_fraction=.5*sign,yaw_rate_deg_s=4.*sign)
            order=Order('search',None,None,OBJECTIVE,'test')
            for room in (1.55,3.):
                water=sea()
                water.field.field[:]=room-sign*(np.arange(401)[None,:]*.1-20.)
                selected,_,why=steer(model,own,Controls(4,sign),sign*26.%360.,order,
                                    water,[],[],sum(hull_capsule(KLEBER)),waypoint=OBJECTIVE)
                if room==1.55:
                    self.assertEqual(why,'preserve_helm_release')
                    self.assertEqual(selected,Controls(4,sign))
                    self.assertLess(water.audit['releaseGapKm'],0.)
                    self.assertGreater(water.audit['minimumKm'],.1)
                else:
                    self.assertEqual(selected,Controls(4,sign*2))

    def test_half_helm_near_a_bank_must_leave_room_to_recentre(self):
        # 15_NE_NORTH 67-69. A tiny change of waypoint introduced a
        # latched half helm whose late recenter would enter the bank.
        for pid in KLEBER_FAMILY:
            model,_,state=boat(pid)
            order=Order('search',None,None,OBJECTIVE,'test')
            for sign in (-1,1):
                for gap in (.56,3.):
                    water=sea()
                    water.field.field[:]=gap-sign*(np.arange(401)[None,:]*.1-20.)
                    cmd,_,why=steer(model,state,Controls(4,0),sign*2.6%360.,order,
                         water,[],[],sum(hull_capsule(pid)),waypoint=OBJECTIVE)
                    self.assertEqual(cmd,Controls(4,0 if gap==.56 else sign))
                    if gap==.56:
                        self.assertEqual(why,'preserve_helm_release')
                        self.assertLess(water.audit['releaseGapKm'],.11)
                        self.assertGreater(water.audit['minimumKm'],.11)

    def test_rejected_fix_is_not_a_firing_track_or_a_visibility_loss(self):
        history=ContactHistory()
        q=replace(contact(3,pid=MARCEAU,kind='Destroyer'),tracked=False)
        def observe(t):
            return history.update(t,[replace(q,pos=ANCHOR+XY(0.,2.-.12*t))])[0]
        for t in (0.,.6,1.2):p=observe(t)
        self.assertTrue(p.tracked)
        key=(q.id,q.parameter)
        self.assertEqual(history.update(1.22,[],rejected_fixes=[key]),())
        self.assertEqual(history.last_seen[key],1.2)
        self.assertTrue(observe(1.25).tracked)
        self.assertEqual(history.update(1.26,[]),())
        self.assertFalse(observe(1.28).tracked)
        history.update(2.2,[],rejected_fixes=[key])
        self.assertNotIn(key,history.points)
        self.assertNotIn(key,history.last_seen)

    def test_resolve_stopped_bow_then_reenter_with_way_on(self):
        for pid in KLEBER_FAMILY:
            model,kit,own=boat(pid,speed=0.)
            own=replace(own,heading_deg=180.,engine_power=0.,engine_previous_gear=0)
            water=sea()
            water.field.field[:]=np.arange(400,-1,-1)[:,None]*.1-19.51
            order=Order('search',None,None,OBJECTIVE,'test')
            radius=sum(hull_capsule(pid))
            state=Controls(0,0)
            def select(contacts=()):
                return steer(model,own,state,0.,order,water,contacts,(),radius,waypoint=OBJECTIVE)
            cmd,path,reason=select()
            self.assertEqual((cmd.telegraph,reason),(-1,'back_clear_of_shore'))
            self.assertGreater(path[-1,1],own.north+.3)
            self.assertGreaterEqual(min(path[:,1]),own.north-.001)
            state=cmd
            own=model.advance(own,cmd,.5)
            self.assertEqual(select()[0].telegraph,-1)
            self.assertGreaterEqual(select([(37,ANCHOR+XY(0.,.61),XY(0.,0.),.14,True)])[0].telegraph,0)
            own=replace(own,x=20.,north=22.,heading_deg=30.,rudder_fraction=0.,speed_knots=-6.)
            self.assertGreaterEqual(select()[0].telegraph,2)
            self.assertIsNone(water.backing)
