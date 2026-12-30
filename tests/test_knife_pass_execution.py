"""Co-op pass regressions. Real f207/f215 measurements, plus mirrored controls."""
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from wows_autopilot.ship_identity import KLEBER_FAMILY
from tests.test_knife_duty import (boat, mounts, contact, sea, ledger, KLEBER, FULL,
                                   OBJECTIVE, ANCHOR)
from wows_autopilot.fleet_motion import hull_capsule
from wows_autopilot.knife_fire import plan_release, Solution
from wows_autopilot.knife_geometry import XY, centre, difference, unit
from wows_autopilot.knife_navigation import desired_bow, turn_timing
from wows_autopilot.knife_policy import PassPolicy
from wows_autopilot.knife_view import KnifeView, Sight


class PassExecutionTests(TestCase):
    def test_steering_uses_the_selected_intercept_after_a_shore_waypoint(self):
        # Okinawa #207. Run the same tactical situation on either hull and bank.
        for parameter in KLEBER_FAMILY:
            model,kit,base=boat(parameter)
            for side in (1,-1):
                m=replace(base,heading_deg=(-38.24*side)%360.,speed_knots=39.,
                          yaw_rate_deg_s=2.67*side,rudder_fraction=.595*side)
                q=contact(2,3.565*side,3.795,angle=180.+44.82*side,kn=30.36,kind='Cruiser',
                          pid=3760109264)
                policy=PassPolicy()
                policy.configure_water(sea(),sum(hull_capsule(parameter)),.74,kit)
                policy.focus,policy.side,policy.encounter_heading=q.id,side,(39.37*side)%360.
                tubes=mounts(kit,cam=96.8*side,heading=m.heading_deg)
                inv=ledger(kit).observe(1.,tubes)
                cmd=replace(FULL,rudder=side*2)
                order=policy.choose(m,.145,[q],inv,tubes,OBJECTIVE,2.,width=40.,height=40.,
                                    turn_timing=turn_timing(model,m,cmd))
                self.assertEqual(order.target.id,q.id)
                self.assertEqual(order.encounter_axis,policy.encounter_heading)
                def steer(p):
                    return desired_bow(m,order,p,.145,order.encounter_axis)
                self.assertAlmostEqual(steer(ANCHOR+XY(0.,1.)),0.)
                self.assertGreater(side*difference(steer(order.aim),m.heading_deg),45.)
                self.assertLess(abs(difference(steer(order.aim),(order.aim-ANCHOR).bearing())),12.)

    def test_both_possible_racks_can_finish_without_waiting_for_one_more_lane(self):
        # Shoreside #215, current observed tube bearings, ammo, pose and HP.
        model,kit,m=boat(KLEBER)
        own=replace(m,heading_deg=322.93913,speed_knots=51.43845,yaw_rate_deg_s=.00567,
                    course_slip_deg=.00955)
        q=replace(contact(8,.189165,.602816,angle=177.448,kind='Destroyer',pid=4074648880),
                  velocity=XY(.00280712,-.05070979),turn=1.184142,hp=13790.,max_hp=24400.)
        front,rear=[r for r in mounts(kit) if r.side==1]
        tubes=(replace(front,yaw=23.69797,offset=XY(.01023759,-.00269995)),
               replace(rear,yaw=22.05623,offset=XY(.01025557,-.05763298)))
        def shot(target=q,racks=tubes,lock=True,friends=(),water=None):
            return plan_release(kit,own,model,FULL,target,1,racks,24.03404,water or sea(),
                                friends,lock=lock,selected=True,angular=True,convergence=1.53705)
        clear=shot()
        self.assertTrue(clear.fire)
        self.assertEqual(len(clear.keys),2)
        self.assertGreaterEqual(clear.sufficient,q.hp)
        self.assertAlmostEqual(clear.sufficient,18868.)
        # A fresh bow is also less saturated. Use a synthetic larger pool
        # that still needs the extra lane even with fresh compartments.
        self.assertFalse(shot(replace(q,hp=34000.,max_hp=34000.)).fire)
        self.assertFalse(shot(replace(q,hp=None)).fire)
        # A future higher-count approach obstructed at the later launch
        # position must not hold today's unobstructed release.
        receding=Mock()
        receding.clear.side_effect=lambda start,end,*a,**kw:start.north<20.034
        self.assertTrue(shot(replace(q,hp=None),water=receding).fire)
        self.assertFalse(shot(lock=False).fire)
        self.assertFalse(shot(racks=(tubes[0],replace(tubes[1],aligned=False))).fire)
        ally=(centre(own)+unit(24.)*.55,XY(0.,0.),.15)
        self.assertEqual(shot(friends=[ally]).reason,'ally_in_fan')
        land=sea()
        land.field.field[196:198,199:205]=-1.
        self.assertEqual(shot(water=land).reason,'blocked_terrain')

    def test_view_handoff_is_early_but_never_licenses_out_of_range_shots(self):
        for pid in KLEBER_FAMILY:
            model,kit,own=boat(pid)
            for side in (-1,1):
                q=contact(x=1.5*side,y=1.65,angle=180.,kn=32.)
                cam=(q.pos-ANCHOR).bearing()
                tubes=mounts(kit,cam=cam)
                def compute(selected,lock):
                    return plan_release(kit,own,model,FULL,q,side,tubes,cam,sea(),[],lock=lock,selected=selected)
                self.assertEqual(compute(False,False).reason,'select_torpedoes')
                self.assertEqual(compute(True,False).reason,'acquire_lock')
                pending=compute(True,True)
                self.assertEqual(pending.reason,'track_inbound')
                self.assertIsNotNone(pending.reference)
                self.assertFalse(pending.fire)

    def test_fan_switch_noise_is_filtered_but_the_actual_line_keeps_moving(self):
        _,kit,own=boat(KLEBER)
        tubes=mounts(kit)
        cam=359.
        view=KnifeView(None,900.)
        q=contact(11)
        moves=[]
        for i in range(16):
            ref=(359.+.5*i)%360.
            desired=ref+(-1 if i%2 else 1)*.7
            obs=NS(time=100.+.025*i,camera=cam,racks=tubes,locked={q.id},slot=2)
            io=NS(aim_step=lambda x,y:moves.append(x))
            count=len(moves)
            view._train(io,obs.time,obs,q,1,Solution(desired,'align_fan',reference=ref,rate=20.))
            if len(moves)>count:
                cam=(cam+moves[-1]/view.scale)%360.
        self.assertLess(abs(difference(cam,ref)),1.2)
        self.assertLessEqual(sum(1 for m in moves if m<0),1)
        # A new side must not inherit the first bank's error.
        obs.time+=.025
        view._train(io,obs.time,obs,q,-1,Solution(271.,'align_fan',reference=270.))
        self.assertAlmostEqual(view.last_yaw[2],1.)

    def test_preparing_during_a_coastal_correction_does_not_grant_a_release(self):
        from tests.test_knife_cycle import full, info, lens
        model,kit,own=boat(KLEBER)
        tubes=mounts(kit)
        q=contact(4,1.,1.5)
        w,f=full(kit,lens(kit,own,[q],100.,0.,0,None,tubes),1,100.,info(True),[q])
        book=ledger(kit)
        state=book.observe(100.,tubes)
        owner=NS(kit=kit,salvos=book,water=sea(),field_binding=NS(source='field'),
                 fleet_models=NS(for_world=lambda w:(model,None)))
        body=dict(phase='pass',side=1,guard='brake_for_shore',generation=state.generation,
                  angularOpportunity=True)
        gate=NS(current=lambda d:True,times=lambda:dict(now_game=100.),accepted_focus=q.id,
                lease=NS(side=1))
        decision=dict(focus_id=q.id,navigation={},foundation=dict(proposal=dict(strategy=dict(knife=body))))
        rt=NS(training_gate=gate,world=w,frame=f,decision=decision,events=[],_operator_helm_only=False,
              input_handoff=None,_current_sample=lambda stage:True,_torpedo_clicks_left=lambda:8)
        io=Mock()
        view=KnifeView(owner,900.)
        view.sight=Sight(100.,0,0.,own,FULL,tubes,(q,),frozenset(),None)
        with patch('wows_autopilot.knife_view.plan_release',return_value=Solution(60.,'select_torpedoes')):
            view.tick_view(rt,io,True,True)
        io.knife_select.assert_called_once()
        view.sight=replace(view.sight,slot=2,locked=frozenset((q.id,)),forecast=Mock())
        with patch('wows_autopilot.knife_view.plan_release',return_value=Solution(60.,'release',fire=True)):
            view.tick_view(rt,io,True,False)
        self.assertEqual(rt.events[-1]['state'],'preparing_during_shore_maneuver')
        io.training_torpedo_click.assert_not_called()
        decision['navigation']['foundation_safety_override']=True
        io.reset_mock()
        view.tick_view(rt,io,True,False)
        self.assertFalse(io.method_calls)
