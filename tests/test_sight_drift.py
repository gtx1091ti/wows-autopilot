"""Feed-forward is evaluated in one measured camera, never in shot coordinates."""
from unittest import TestCase
from wows_autopilot.sight_drift import SightDrift, TriggerAlignment, tracking_goal
from wows_autopilot.cadenced_aim import CadencedAim


class SightDriftTests(TestCase):
    def setUp(self):
        self.tracker=SightDrift()

    def sample(self, i, offset, *, target=7, final=False, pan=0., body='upper_belt', flight=None):
        t=100.+i*.05
        measurement=dict(observed_game_clock=t,position_native=[i,0.,100.],
            camera_center_native=[pan,2.,0.],camera_rotation_world_to_view=[[1.,0.,0.],[0.,1.,0.],[0.,0.,1.]],
            principal_ui_pixels=[960.,540.],focal_ui_pixels=1000.)
        lead=dict(context=('a',3),target_id=target,observed_at=t,aim_part=body,final=final,
                  offset_native_world=(offset,2. if flight else .4,0.),contact_generation=1,flight_time_s=flight)
        return self.tracker.observe(measurement,lead,t+.004)

    def test_one_range_jump_does_not_start_a_reversal_or_rewrite_a_placement(self):
        # Pursue 8, #8. The reticle switched between surface and body as
        # the measured time changed 4.74 -> 4.63 -> 4.72 s.
        camera=CadencedAim(tolerance_pixels=3.2)
        for i,(x,f) in enumerate(((.2,4.74),(.65,4.74),(-4.53,4.63))):
            self.sample(i,x/10.,pan=i,flight=f)
            error=(x,0.)
            review=self.tracker.isolated_range_step(error,3.2)
            act=camera.observe('same',i,error,i*.05,i*.05+.004,
                fast_review=True,tracking=True,isolated_range_step=review)
        self.assertEqual(act['state'],'range_step_review')
        self.assertFalse(camera.step(.125))
        self.assertFalse(self.tracker.isolated_range_step((12.,0.),3.2))
        self.sample(3,-.51,pan=3,flight=4.63)
        self.assertFalse(self.tracker.isolated_range_step((-5.1,0.),3.2))
        self.assertEqual(camera.observe('same',3,(-5.1,0.),.15,.154,
                fast_review=True,tracking=True)['state'],'new_preaim_trajectory')

    def test_genuine_flight_trend_or_already_moving_target_has_no_hold(self):
        for xs,fs in [((.2,.3,.8),(4.5,4.6,4.7)),((.4,.5,1.),(4.75,4.74,4.62))]:
            self.tracker.clear()
            for i,(x,f) in enumerate(zip(xs,fs)):
                self.sample(i,x,pan=i,flight=f)
            self.assertFalse(self.tracker.isolated_range_step((7.,0.),3.2))

    def test_pan_and_hull_translation_do_not_trigger_a_correction(self):
        for i in range(14):
            self.assertIsNone(self.sample(i,1.,pan=2.*i))

    def test_forecast_is_bounded_and_a_change_in_direction_revokes_it(self):
        self.assertIsNone(self.sample(0,0.))
        self.assertIsNone(self.sample(1,.2))
        rate=self.sample(2,.4)
        self.assertTrue(35.<rate[0]<40.)
        e=(3.,0.)
        goal=tracking_goal(e,rate,.09,3.2)
        self.assertGreater(goal[0],6.)
        self.assertLessEqual(tracking_goal(e,(500.,0.),1.,3.2)[0],3.+3.2*1.6)
        self.assertIsNone(self.sample(3,.3))
        self.assertIsNone(self.sample(4,.5,final=True))
        self.assertIsNone(self.sample(5,.7))
        self.assertIsNone(self.sample(6,.9))

    def test_identity_anchor_and_time_gaps_are_independent(self):
        self.sample(0,0.)
        self.sample(1,.2)
        self.assertIsNone(self.sample(2,.4,target=8))
        self.sample(3,.6,target=8)
        self.assertIsNone(self.sample(4,.8,target=8,body='bow_low'))
        self.sample(5,1.,target=8,body='bow_low')
        self.assertIsNone(self.sample(10,1.2,target=8,body='bow_low'))

    def test_only_confirmed_rising_relative_drift_uses_faster_motor_forecast(self):
        # Same hull, successive shifts of 1, 1.5 and 2.25 pixels.
        for i,x in enumerate((0.,.1,.25)):
            veto=self.sample(i,x,pan=i)
        self.assertEqual(self.tracker.motor_rate,veto)
        veto=self.sample(3,.475,pan=3)
        rate=self.tracker.motor_rate
        self.assertGreater(rate[0],veto[0])
        self.assertLessEqual(rate[0],45.01)
        self.assertLess(abs(tracking_goal((0.,0.),rate,.05,3.2)[0]-2.25),
                        abs(tracking_goal((0.,0.),veto,.05,3.2)[0]-2.25))
        self.assertIsNone(self.sample(4,.4,pan=4))
        self.assertIsNone(self.tracker.motor_rate)

    def test_deceleration_does_not_drag_the_old_high_camera_rate_into_the_turn(self):
        for i,x in enumerate((0.,.3,.45)):
            veto=self.sample(i,x,pan=i)
        self.assertLess(self.tracker.motor_rate[0],veto[0])
        self.assertGreaterEqual(self.tracker.motor_rate[0],29.)
        self.assertIsNone(self.sample(3,.6,target=9))
        self.assertIsNone(self.tracker.motor_rate)
        self.assertIsNone(self.sample(4,.8,target=9))
        veto=self.sample(5,1.1,target=9)
        self.assertEqual(self.tracker.motor_rate,veto)

    def test_motor_forecast_uses_read_clock_and_skips_a_known_unsettled_slot(self):
        for age,expected in ((.004,.055),(.024,.110)):
            camera=CadencedAim(tolerance_pixels=3.2)
            action=camera.observe('same',1,(4.,0.),10.,10.+age,tracking=True,fast_review=True,
                                  sight_rate=(20.,0.),callback_period=.055)
            self.assertEqual(action['state'],'new_preaim_trajectory')
            self.assertAlmostEqual(action['predicted_feedback_s'],expected)
            self.assertAlmostEqual(action['drift_ui'][0],expected*20.)
            self.assertLessEqual(action['duration_seconds']+age+.03,expected+.009)
        camera=CadencedAim(tolerance_pixels=3.2)
        aligned=camera.observe('same',1,(1.,0.),10.,10.024,tracking=True,fast_review=True,
                                ready_final=True,sight_rate=(80.,0.),callback_period=.055)
        self.assertEqual(aligned['state'],'inside_deadband')

    def test_forecast_cannot_turn_a_measured_trim_into_a_long_stroke(self):
        camera=CadencedAim(tolerance_pixels=3.211)
        camera.reference_scale=(1.013774,.419812)
        error=(10.52,-.10)
        action=camera.observe('same',418,error,100.,100.010,tracking=True,fast_review=True,
                              sight_rate=(43.,0.),callback_period=.051,
                              approach=TriggerAlignment(.079,.070,error,(10.24,.18)))
        self.assertAlmostEqual(action['base_displacement_counts'][0],error[0]/camera.reference_scale[0])
        self.assertLess(action['duration_seconds'],.061)
        self.assertNotIn('drift_ui',action)
        self.assertEqual(action['state'],'new_preaim_trajectory')
        # A real large turn cannot take the short-stroke path.
        wide=CadencedAim(tolerance_pixels=3.211)
        long=wide.observe('same',418,(50.,0.),100.,100.010,tracking=True,fast_review=True,
                          sight_rate=(43.,0.),callback_period=.051)
        self.assertGreater(long['duration_seconds'],.1)
        self.assertAlmostEqual(long['base_displacement_counts'][0],50./wide.reference_scale[0])

    def test_no_voluntary_centring_if_the_next_settled_slot_is_too_late(self):
        alignment=TriggerAlignment(.07,.06,(2.,0.),(2.,0.))
        point,last=alignment.placement((2.,0.),(4.2,0.),(20.,0.),.055,.024,.03,3.2,
                                       feedback_horizon=.11)
        self.assertFalse(last)
        self.assertAlmostEqual(point[0],4.2)

    def test_motor_can_use_two_agreeing_segments_around_a_range_jump(self):
        for after in (.235,-.235):
            self.tracker.clear()
            # Same signed movement on either side of a ranging artifact
            # can support a trim but must not change the release veto rate.
            for i,(x,f) in enumerate(((.0,4.92),(.094,4.91),(-.507,4.75),(-.507+after,4.75))):
                rate=self.sample(i,x,flight=f,pan=i)
            if after>0:
                self.assertIsNone(rate)
                self.assertTrue(18.<self.tracker.motor_rate[0]<22.)
            else:
                self.assertLess(self.tracker.motor_rate[0],0.)
            self.assertIsNone(self.sample(4,.25,flight=4.74,target=8))
            self.assertIsNone(self.tracker.motor_rate)

    def test_continued_range_change_or_a_long_gap_cannot_bridge_the_jump(self):
        for i_final,flight in ((3,4.68),(5,4.75)):
            self.tracker.clear()
            for i,(x,f) in enumerate(((.0,4.92),(.094,4.91),(-.507,4.75))):
                self.sample(i,x,flight=f,pan=i)
            self.assertIsNone(self.sample(i_final,-.272,flight=flight,pan=i_final))
            self.assertIsNone(self.tracker.motor_rate)

    def test_single_distance_jump_does_not_create_a_new_acceleration(self):
        for i,(x,f) in enumerate(((.0,4.),(.15,4.),(.36,4.),(.67,4.3))):
            veto=self.sample(i,x,flight=f,pan=i)
        self.assertEqual(self.tracker.motor_rate,veto)

    def test_real_release_cannot_be_displaced_for_a_predicted_crossing(self):
        for ready in (True,False):
            camera=CadencedAim(tolerance_pixels=3.2)
            observed=camera.observe('one',1,(1.6,0.),0.,.002,
                fast_review=True,tracking=True,ready_final=ready,sight_rate=(40.,0.))
            self.assertEqual(observed['state'],'inside_deadband' if ready else 'new_preaim_trajectory')
            self.assertEqual(camera.state,'holding' if ready else 'moving')
