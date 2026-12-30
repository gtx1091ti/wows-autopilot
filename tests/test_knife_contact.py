"""Motion, visibility and enforcement for a fully discharged DD. No game inputs."""
from dataclasses import replace
import unittest
import numpy as np

from tests.test_knife_duty import ANCHOR, FULL, OBJECTIVE, boat, contact, ledger, mounts, sea
from wows_autopilot.control_rollout import Controls
from wows_autopilot.fleet_motion import hull_capsule
from wows_autopilot.knife_contact import ContactMotion, closest_contact, contact_command, last_bank_turn
from wows_autopilot.knife_geometry import XY, unit
from wows_autopilot.knife_navigation import steer
from wows_autopilot.knife_policy import DESTROYED, RELOAD, Inventory, Order, PassPolicy
from wows_autopilot.ship_identity import KLEBER_FAMILY, KLEBER, LIBERTAD


class SpentRackTests(unittest.TestCase):
    """Ice Islands 293–300. Temporary damage follows four actual launches."""
    def launch(self,kit,count):
        book=ledger(kit)
        racks=list(mounts(kit))
        book.observe(0.,racks)
        for i in range(count):
            book.submitted(1.+i,[racks[i].key],42)
            racks[i]=replace(racks[i],state=RELOAD)
            book.observe(1.25+i,racks)
        return book,racks

    def test_repairing_a_spent_mount_keeps_the_same_intercept_until_rearmed(self):
        for pid in KLEBER_FAMILY:
            _,kit,_=boat(pid)
            for i in range(4):
                book,racks=self.launch(kit,4)
                repair=list(racks)
                repair[i]=replace(racks[i],state=7,status=2,hp=1101.46)
                for t,rows in ((5.,repair),(7.3,repair),(7.8,racks)):
                    state=book.observe(t,rows)
                    self.assertTrue(state.ram)
                    self.assertEqual(state.generation,0)
                self.assertEqual(sum(e['kind']=='knife_all_spent' for e in book.drain()),1)
                repair[(i+1)%4]=mounts(kit)[(i+1)%4]
                resumed=book.observe(8.,repair)
                self.assertFalse(resumed.ram)
                self.assertEqual(resumed.generation,1)
                self.assertEqual(len(resumed.ready),1)

    def test_cannot_count_a_damaged_tube_as_a_launch_or_grant_new_permission(self):
        _,kit,_=boat(KLEBER)
        book,rows=self.launch(kit,3)
        book.submitted(4.,[rows[-1].key],42)
        rows[-1]=replace(rows[-1],state=7,status=2,hp=1101.46)
        self.assertFalse(book.observe(4.2,rows).ram)
        state=book.observe(6.,rows)
        self.assertFalse(state.ram)
        self.assertEqual(len(state.spent),3)
        self.assertFalse(book.observe(7.,[replace(r,state=RELOAD,status=0) for r in rows]).ram)

    def test_unrecognized_and_destroyed_states_suspend_contact_even_after_four(self):
        _,kit,_=boat(KLEBER)
        for state,status,hp in ((7,0,1101.),(7,2,0.),(DESTROYED,2,0.),(6,2,1101.)):
            book,rows=self.launch(kit,4)
            rows[3]=replace(rows[3],state=state,status=status,hp=hp)
            self.assertFalse(book.observe(5.,rows).ram)
            rows[3]=replace(rows[3],state=7,status=2,hp=1101.)
            self.assertFalse(book.observe(5.5,rows).ram)


def bank_scene(side,offset=.98,pid=KLEBER):
    model,kit,state=boat(pid,54.31)
    state=replace(state,rudder_fraction=.2182*side,yaw_rate_deg_s=2.78*side,course_slip_deg=2.506*side,
                  boost_remaining_s=114.,engine_power=5.90,engine_cruising=True)
    q=replace(contact(9,side*offset,1.865,180.+12.5*side,30.,pid=3540989136),hp=73500.,max_hp=73500.)
    racks=mounts(kit,{r.key:RELOAD for r in kit.weapons if r.side!=side},cam=35.*side)
    inv=Inventory(frozenset(r.key for r in racks if r.ready),
                  frozenset(r.key for r in racks if not r.ready),frozenset(),(),False,0)
    order=Order('pass',q,side,q.pos,'incoming_launcher_available')
    return model,state,Controls(4,side),FULL,order,kit,racks,inv,sea(),()


class LastBankTests(unittest.TestCase):
    """Mirror the approach at frame 272 without an active battle or input."""
    def test_can_keep_a_turn_only_while_preserving_a_complete_fan(self):
        for pid in KLEBER_FAMILY:
            for sign in (-1,1):
                args=bank_scene(sign,pid=pid)
                control,info=last_bank_turn(*args)
                self.assertEqual(control.rudder,sign)
                self.assertIn(control.telegraph,(3,4))
                self.assertGreater(info['originalGapKm'],0.)
                self.assertLess(info['projectedGapKm'],0.)
                self.assertLess(info['window'],info['exit'])
                self.assertFalse(args[7].ram)
                if pid==KLEBER and sign==1:
                    self.assertEqual(control.telegraph,3)

    def test_no_setup_on_ineligible_or_invalid_passes(self):
        model,own,current,pref,order,kit,racks,inv,water,traffic=bank_scene(1)
        def candidate(o=order,s=inv,rc=racks,c=current):
            return last_bank_turn(model,own,c,pref,o,kit,rc,s,water,traffic)
        self.assertIsNone(candidate(s=replace(inv,spent=frozenset())))
        self.assertIsNone(candidate(s=replace(inv,ram=True)))
        self.assertIsNone(candidate(s=replace(inv,disabled=inv.spent)))
        self.assertIsNone(candidate(c=FULL))
        self.assertIsNone(candidate(o=replace(order,following=order)))
        self.assertIsNone(candidate(rc=racks[:3]))
        self.assertIsNone(candidate(rc=tuple(replace(x,yaw=240.) for x in racks)))
        for changes in (dict(tracked=False),dict(hp=0),dict(velocity=XY(0.,.09)),
                        dict(kind='Destroyer'),dict(kind='Submarine')):
            self.assertIsNone(candidate(o=replace(order,target=replace(order.target,**changes))))

    def test_ally_in_the_launch_fan_vetoes_the_setup(self):
        base=bank_scene(1)
        ally=(77,ANCHOR+XY(.62,.95),XY(0.,0.),.3,True)
        self.assertIsNone(last_bank_turn(*base[:-1],(ally,)))

    def test_anticipated_final_launch_does_not_waive_target_collision(self):
        model,own,current,pref,order,kit,racks,inv,water,_=bank_scene(1)
        # This alternate motion would bring the same target into our path.
        # A hypothetical launch never lets steer exempt the contact.
        target=order.target
        traffic=((target.id,ANCHOR+XY(.58,1.6),XY(0.,-.02),.1,False),)
        def setup(preferred):
            return Controls(3,1),dict(id=target.id)
        steer(model,own,current,0.,order,water,traffic,(),sum(hull_capsule(KLEBER)),
              waypoint=order.aim,bank_turn=setup)
        self.assertNotIn('lastBank',water.audit)


class ContactTests(unittest.TestCase):
    def setUp(self):
        self.model,self.kit,self.own=boat(KLEBER)
        self.water=sea()
        self.radius=sum(hull_capsule(KLEBER))
        self.policy=PassPolicy()
        self.policy.configure_water(self.water,self.radius,.74,self.kit)
        self.racks=mounts(self.kit)
        self.inv=Inventory(frozenset(),frozenset(x.key for x in self.racks),frozenset(),(),True,0,True)

    def test_bow_can_make_contact_with_an_inner_station_before_a_bank(self):
        # Old centre-on-centre navigation tested a point in the bank.
        # Use a stationary target and an actual shore field, not a mocked route.
        for side in (-1,1):
            self.policy.reset()
            self.water=sea()
            self.policy.configure_water(self.water,self.radius,.74,self.kit)
            field=self.water.field
            x=np.arange(401)*field.dx-20.
            y=field.n0+field.height/2-np.arange(401)*field.dn
            field.field[:]=np.minimum(23.19-y[:,None],10.+side*x[None,:])
            q=contact(88,side*.06,3.,180.,0.)
            self.assertFalse(self.water.clear(ANCHOR,q.pos,self.radius+.12))
            pick=self.policy._ram_rank(self.own,.14,q,0.,10.,.74,None)
            self.assertIsNotNone(pick)
            self.assertTrue(self.water.clear(ANCHOR,pick[2],self.radius+.12))
            self.assertGreater(pick[2].north,22.5)
            self.assertLess(pick[2].north,23.)
            self.assertLess(pick[1],3./.14)

    def test_behind_land_has_no_direct_contact(self):
        q=contact(10,0.,4.,180.,0.)
        self.water.field.field[168:178,:]=-1.
        self.assertIsNone(self.policy._ram_rank(self.own,.14,q,0.,10.,.74,None))

    def test_repeated_markers_do_not_fake_deceleration(self):
        model=ContactMotion()
        for n in range(13):
            q=contact(4,0.,4.-.06*(n//2),180.,34.-n)
            model.update(n*.5,[q])
        self.assertEqual(model.acceleration(q),0.)

    def test_measured_slowdown_never_generates_unobserved_reverse(self):
        model=ContactMotion()
        origin=contact(3,0.,5.,180.,30.)
        for n in range(11):
            t=.5*n
            q=replace(origin,pos=ANCHOR+XY(0.,5.-(.08*t-.003*t*t)),
                      velocity=XY(0.,-(.08-.006*t)))
            model.update(t,[q])
        a=model.acceleration(q)
        self.assertLess(a,0.)
        ahead=unit(q.heading)
        p0=model.project(q,8.,a)[0]
        p1=model.project(q,14.,a)[0]
        self.assertLess((p0-q.pos).norm(),(q.at(8.)-q.pos).norm())
        self.assertGreaterEqual((p1-p0).dot(ahead),-1.e-8)
        self.assertEqual(model.acceleration(replace(q,parameter=KLEBER)),0.)
        model.update(6.,[])
        self.assertEqual(model.acceleration(q),0.)

    def test_disallowed_contacts_never_request_steering(self):
        def forbidden(*_):
            self.fail('not eligible for a local contact plan')
        for change in (dict(kind='Submarine'),dict(kind='Destroyer'),dict(hp=0),dict(tracked=False),
                       dict(heading=None),dict(pos=ANCHOR+XY(0.,-1.))):
            q=replace(contact(88),**change)
            self.assertIsNone(contact_command(ContactMotion(),self.model,self.own,FULL,KLEBER,q,forbidden,FULL))

    def test_swept_hulls_and_a_miss_on_each_side(self):
        for pid in KLEBER_FAMILY:
            own,other=hull_capsule(pid),hull_capsule(LIBERTAD)
            samples=[(XY(0.,0.),0.)]*4
            for sign in (-1.,1.):
                miss=[[sign*.45,x,0.]for x in (-.7,-.4,-.1,.2)]
                through=[[sign*.015,x,0.]for x in (-.7,-.4,-.1,.2)]
                self.assertGreater(closest_contact(miss,samples,own,other)[0],0.)
                self.assertLess(closest_contact(through,samples,own,other)[0],0.)

    def test_shortcut_decision_cannot_exempt_a_second_hull(self):
        for pid in KLEBER_FAMILY:
            model,kit,state=boat(pid)
            q=contact(17,0.,1.7,180.,30.)
            order=Order('ram',q,None,q.pos,'earliest_large_intercept')
            for ally in (True,False):
                traffic=((q.id if ally else q.id+1,ANCHOR+XY(0.,.48),XY(0.,0.),.24,ally),)
                _,_,why=steer(model,state,FULL,0.,order,self.water,traffic,(),sum(hull_capsule(pid)),
                       waypoint=order.aim,contact_model=(ContactMotion(),pid))
                self.assertNotIn('contactPlan',self.water.audit)
                self.assertNotEqual(why,'advance')

    def test_mirrored_crossing_needs_a_powered_turn_and_keeps_target_identity(self):
        for pid in KLEBER_FAMILY:
            model,_,state=boat(pid)
            for sign in (-1,1):
                q=contact(17,sign*.40,1.5,180.,28.)
                order=Order('ram',q,None,q.pos,'earliest_large_intercept')
                cmd,_,why=steer(model,state,FULL,sign*15.%360.,order,self.water,(),(),
                    sum(hull_capsule(pid)),waypoint=order.aim,contact_model=(ContactMotion(),pid))
                self.assertGreater(cmd.telegraph,0)
                self.assertGreater(cmd.rudder*sign,0)
                self.assertEqual(why,'advance')
                self.assertEqual(self.water.audit['contactPlan']['id'],q.id)
                self.assertTrue(self.water.audit['contactPlan']['intersects'])

    def test_do_not_price_a_braking_turn_on_unconfirmed_opposite_helm(self):
        q=contact(7,.2,1.8)
        plan=contact_command(ContactMotion(),self.model,self.own,Controls(4,-2),KLEBER,q,
            lambda *args:self.fail('still turning away'),Controls(4,2))
        self.assertIsNone(plan)

    def test_a_real_rack_reloading_ends_the_contact_plan_on_observed_readiness(self):
        for side in (-1,1):
            self.policy.reset()
            q=contact(5,side*.9,2.8)
            order=self.policy.choose(self.own,.14,[q],self.inv,self.racks,OBJECTIVE,1.,width=40.,height=40.)
            self.assertEqual(order.phase,'ram')
            active=frozenset([next(r.key for r in self.racks if r.side==side)])
            loaded=replace(self.inv,ram=False,ready=active,spent=self.inv.spent-active,generation=1)
            order=self.policy.choose(self.own,.14,[q],loaded,self.racks,OBJECTIVE,2.,width=40.,height=40.)
            self.assertEqual((order.phase,order.side),('pass',side))
