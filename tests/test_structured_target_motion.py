import unittest
from math import sin,cos,hypot
from wows_autopilot.structured_target_motion import StructuredTargetMotion,displacement,SPEED_SCALE


class StructuredTargetMotionTests(unittest.TestCase):
    def track(self,position,heading=lambda t:0.):
        model=StructuredTargetMotion(35)
        for i in range(61):
            t=i*.1;x,z=position(t)
            model.update({'observed_game_clock':t,'position_native':[x/.03,0,z/.03],'target_ui_id':7},heading(t),context=('s',1),sequence=i,native_unit_km=.03)
        return model

    def test_registered_older_map_history_shortens_warmup_only_with_matching_endpoint_motion(self):
        coarse=StructuredTargetMotion(35);projected=StructuredTargetMotion(35)
        for i in range(61):
            t=i*.1
            def observe(track,x,z):
                track.update({'observed_game_clock':t,'target_ui_id':7,'position_native':[x/.03,0,z/.03]},0.,
                             context=('s',1),sequence=i,native_unit_km=.03)
            if i%5==0:observe(coarse,2.,1.+.05*t)
            if t>=3.5:observe(projected,0.,.05*t)
        local=projected.estimate(6.);self.assertFalse(local['final_fire_eligible'])
        result=projected.with_map_history(coarse,6.,9.,local)
        self.assertTrue(result['final_fire_eligible']);self.assertGreaterEqual(result['history_span_s'],4.5)
        self.assertEqual(result['position_km'],local['position_km'])
        self.assertLess(result['map_history']['forecast_disagreement_m'],1e-6)
        self.assertIsNone(projected.with_map_history(coarse,6.,9.,dict(local,velocity_km_s=[.02,0.])))
        self.assertIsNone(projected.with_map_history(coarse,7.,9.,local))
        coarse.context=('s',1,9);self.assertIsNone(projected.with_map_history(coarse,6.,9.,local))

    def test_high_rate_uses_only_two_seconds_including_wrapped_turns(self):
        from wows_autopilot.structured_target_motion import final_history_ready
        import math
        track=StructuredTargetMotion(34,sample_period=.12,high_rate=True)
        for i in range(41):
            t=i*.05
            angle=math.radians(358+3*t)
            x,n=-math.cos(angle),math.sin(angle)
            track.update(dict(target_ui_id=1,observed_game_clock=t,position_native=[x/.03,0,n/.03]),angle%(2*math.pi),
                         context=('battle',7),sequence=i,native_unit_km=.03)
        fast=track.estimate(t)
        self.assertEqual(fast['model_kind'],'short_turn_endpoint')
        self.assertEqual(fast['history_qualification']['sample_count'],41)
        self.assertTrue(final_history_ready(fast,4.))
        self.assertAlmostEqual(math.degrees(fast['turn_rate_rad_s']),3.)
        self.assertFalse(fast['weapon_release_authorized'])
        self.assertFalse(final_history_ready(dict(fast,model_kind='global_map_preaim_seed'),4.))
        self.assertFalse(final_history_ready(fast,float('nan')))
        track.update(dict(target_ui_id=1,observed_game_clock=5.,position_native=[0,0,10]),0.,
                     context=('battle',7),sequence=50,native_unit_km=.03)
        self.assertIsNone(track.estimate(5.))

    def test_center_motion_stays_straight_while_bow_rotates(self):
        from wows_autopilot.structured_target_motion import short_motion_fit
        rows=[dict(game_clock=i*.1,sequence=i,heading_radians=i*.01,
                   position_km=(0.,.01*i)) for i in range(21)]
        s=short_motion_fit(rows,.12)
        self.assertAlmostEqual(s['turn_rate_rad_s'],.1)
        self.assertAlmostEqual(s['observed_track_curvature_rad_s'],0.)
        self.assertLess(abs(s['velocity_km_s'][0]),.001)
        self.assertAlmostEqual(s['velocity_km_s'][1],.1,places=4)

    def test_short_fit_rejects_missing_history_spikes_and_impossible_motion(self):
        from wows_autopilot.structured_target_motion import short_motion_fit
        rows=[dict(game_clock=i*.1,sequence=i,heading_radians=0.,position_km=(0.,.005*i)) for i in range(21)]
        self.assertIsNotNone(short_motion_fit(rows,.09))
        self.assertIsNone(short_motion_fit(rows[:8],.09))
        self.assertIsNone(short_motion_fit(rows[:4]+rows[13:],.09))
        self.assertIsNone(short_motion_fit(rows,.02))
        self.assertIsNone(short_motion_fit([dict(r,heading_radians=.07*i) for i,r in enumerate(rows)],.09))
        rows[11]['position_km']=(.2,0.)
        self.assertIsNone(short_motion_fit(rows,.09))

    def test_fast_samples_do_not_shorten_time_support(self):
        for hz in (30,60,120):
            tracker=StructuredTargetMotion(45,high_rate=True,rolling_only=True)
            for n in range(3*hz+1):
                t=n/hz
                tracker.update(dict(target_ui_id=7,observed_game_clock=t,position_native=(t,0.,t)),
                    .7,context=('trial',1),sequence=n,native_unit_km=.03)
            state=tracker.estimate(3.)
            self.assertTrue(state['final_fire_eligible'])
            self.assertAlmostEqual(state['history_span_s'],2.)
            self.assertEqual(tracker.recent[0]['game_clock'],1.)

    def test_rolling_only_does_not_read_preceding_turn_after_two_seconds(self):
        a=StructuredTargetMotion(45,high_rate=True,rolling_only=True)
        b=StructuredTargetMotion(45,high_rate=True,rolling_only=True)
        for i in range(81):
            t=i/10
            for tracker,x in ((a,.06*min(t-6,0)),(b,0)):
                tracker.update(dict(target_ui_id=1,observed_game_clock=t,position_native=(x/.03,0.,t)),
                    0.,context=('s',1),sequence=i,native_unit_km=.03)
        result=a.estimate(8.)
        self.assertEqual(result['model_kind'],'short_turn_endpoint')
        self.assertEqual(result,b.estimate(8.))
        self.assertAlmostEqual(result['history_span_s'],2.)
        self.assertTrue(all(p['game_clock']>=6. for p in a.rows))
        self.assertTrue(all(p['game_clock']>=6. for p in a.recent))
        self.assertIsNone(a.with_map_history(b,8.,5.,result))
        for i in range(88,94):
            a.update(dict(target_ui_id=1,observed_game_clock=i/10,position_native=(0.,0.,i/10)),
                0.,context=('s',1),sequence=i,native_unit_km=.03)
        self.assertIsNone(a.estimate(9.3))

    def test_two_second_trend_decays_only_at_final_and_within_speed_cap(self):
        from wows_autopilot.structured_target_motion import short_motion_fit
        rows=[dict(sequence=i,game_clock=i*.1,heading_radians=0.,
                   position_km=(0.,SPEED_SCALE*(15*i*.1+.5*(i*.1)**2))) for i in range(21)]
        motion=short_motion_fit(rows,17.2*SPEED_SCALE)
        self.assertTrue(motion['acceleration_evidence']['acceleration_supported'])
        nominal=displacement(motion,6.)
        corrected=displacement(motion,6.,final=True)
        self.assertGreater(corrected[1],nominal[1])
        self.assertLessEqual(corrected[1],6.*17.2*SPEED_SCALE)
        self.assertLessEqual(corrected[1]-nominal[1],6*motion['net_longitudinal_acceleration_km_s2'])
        stable=short_motion_fit([dict(p,position_km=(0.,p['game_clock']*.04)) for p in rows],.1)
        self.assertFalse(stable['acceleration_evidence']['acceleration_supported'])
        self.assertEqual(displacement(stable,6.),displacement(stable,6.,final=True))

    def test_origin_smoothing_is_applied_once_without_changing_the_measurement(self):
        from wows_autopilot.structured_target_motion import short_motion_fit,forecast_offset
        from wows_autopilot.structured_lead import relative_lead,place_relative_lead
        from wows_autopilot.impact_aim_policy import impact_pose
        from wows_autopilot.coarse_aim_points import ShipDimensions
        rows=[dict(sequence=i,game_clock=i*.1,heading_radians=0.,
            position_km=(0.,.004*i+(.006 if i==20 else 0.))) for i in range(21)]
        state=short_motion_fit(rows,.15)
        state.update(context=('s',1),target_id=7)
        self.assertEqual(state['position_km'],rows[-1]['position_km'])
        self.assertLess(state['projection_origin_offset_km'][1],0.)
        self.assertEqual(forecast_offset(state,0.),(0.,0.))
        pose=impact_pose(state,(-1.,0.),4.,final=True)
        lead=relative_lead(state,ShipDimensions(200,8),4.,native_unit_km=.03,final=True)
        m=dict(target_ui_id=7,observed_game_clock=2.,position_native=(0.,0.,state['position_km'][1]/.03))
        point=place_relative_lead(m,lead,2.)
        self.assertAlmostEqual(point[2]*.03,pose['target_center_km'][1])
        with self.assertRaises(ValueError):
            forecast_offset(dict(state,projection_origin_offset_km=(.1,0)),4.)

    def test_combined_origin_and_trend_correction_has_one_shared_budget(self):
        from wows_autopilot.structured_target_motion import short_motion_fit,forecast_offset
        rows=[dict(sequence=i,game_clock=i*.1,heading_radians=0.,
                   position_km=(0.,SPEED_SCALE*(15*i*.1+(i*.1)**2))) for i in range(21)]
        state=short_motion_fit(rows,40*SPEED_SCALE)
        state['projection_origin_offset_km']=(0.,.004)
        self.assertTrue(state['acceleration_evidence']['acceleration_supported'])
        baseline=displacement(state,10.)
        raw=displacement(state,10.,final=True)
        self.assertGreater(raw[1]-baseline[1],.010)
        adjusted=forecast_offset(state,10.,final=True)
        self.assertAlmostEqual(adjusted[1]-baseline[1],.010)
        self.assertAlmostEqual(forecast_offset(state,10.)[1]-baseline[1],.004)
        self.assertEqual(forecast_offset(state,0.,final=True),(0.,0.))

    def test_endpoint_velocity_is_not_window_average(self):
        model=self.track(lambda t:(0.,SPEED_SCALE*(10*t+.5*t*t)))
        state=model.estimate(6.)
        self.assertAlmostEqual(state['velocity_km_s'][1]/SPEED_SCALE,16.,places=6)
        self.assertAlmostEqual(displacement(state,1)[1]/SPEED_SCALE,16.,places=5)
        self.assertTrue(state['acceleration_evidence']['acceleration_supported'])
        self.assertGreater(displacement(state,6,final=True)[1],displacement(state,6)[1])
        self.assertLess(displacement(state,20,final=True)[1],35*SPEED_SCALE*20)

    def test_constant_turn_does_not_claim_throttle(self):
        v=20*SPEED_SCALE;omega=.03
        state=self.track(lambda t:(v*(1-cos(omega*t))/omega,v*sin(omega*t)/omega),lambda t:omega*t).estimate(6.)
        self.assertFalse(state['acceleration_evidence']['acceleration_supported'])
        self.assertFalse(state['actual_controls_known'])
        self.assertAlmostEqual(hypot(*state['velocity_km_s'])/SPEED_SCALE,20,delta=.1)

    def test_stale_and_repeated_measurements_rejected(self):
        model=self.track(lambda t:(0.,.05*t))
        with self.assertRaisesRegex(ValueError,'expired'):model.estimate(7.)
        with self.assertRaisesRegex(ValueError,'advance'):
            model.update({'observed_game_clock':6.,'position_native':[0,0,10],'target_ui_id':7},0.,context=('s',1),sequence=60,native_unit_km=.03)

    def test_roundoff_in_unit_conversion_does_not_erase_history(self):
        model=self.track(lambda t:(0.,.05*t))
        model.update({'observed_game_clock':6.1,'position_native':[0,0,.305/.03],'target_ui_id':7},0.,context=('s',1),sequence=61,native_unit_km=.030000000000000002)
        self.assertIsNotNone(model.estimate(6.1))

    def test_new_target_cannot_inherit_previous_target_velocity(self):
        model=self.track(lambda t:(0.,.05*t))
        model.update({'observed_game_clock':6.1,'position_native':[50,0,-20],'target_ui_id':8},1.,context=('s',1),sequence=61,native_unit_km=.03)
        self.assertIsNone(model.estimate(6.1))
        self.assertEqual(len(model.rows),1)


if __name__=='__main__':unittest.main()
