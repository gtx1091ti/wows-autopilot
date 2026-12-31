import unittest
from types import SimpleNamespace as NS
from wows_autopilot.target_acquisition import TargetAcquisition


class TargetAcquisitionTests(unittest.TestCase):
    def test_rounded_scope_capture_keeps_logical_gain_on_both_axes(self):
        stage=self.frame['components']['global']['stage'][0]['data']
        stage.update(width=853,height=640,widthNotScaled=1280,heightNotScaled=960,scale=1.5)
        self.camera['frustumAngle']=.138*3/4
        self.acq.observe(self.world,self.frame,7,self.reply(506.5,340),None,self.io,100.,0.)
        self.assertEqual(self.acq.route,'scope_body_capture')
        self.assertEqual(self.acq.events[-1]['counts'],(135.,67.5))

    def test_confirmed_wide_lock_without_projection_cannot_wait_twenty_seconds(self):
        from wows_autopilot.target_acquisition import TargetLockTimeout
        self.camera.update(isBinocular=False,frustumAngle=1.24)
        lock=NS(target_id=7,semantics_verified=True)
        for i in range(4):
            self.world.sequence=i+1
            self.acq.observe(self.world,self.frame,7,None,lock,self.io,100+i*.5,i*.5)
        self.world.sequence=5
        with self.assertRaisesRegex(TargetLockTimeout,'without camera progress'):
            self.acq.observe(self.world,self.frame,7,None,lock,self.io,102,2)
        self.assertEqual(self.events,[])

    def test_wide_auto_lock_allows_zoom_without_toggling_lock(self):
        self.camera.update(isBinocular=False,frustumAngle=1.24)
        self.target.screen_xy=(960.,540.)
        reply=self.reply(960,540)
        reply['projection']['target_reference']=dict(state='observed',target_ui_id=7,target={'flags':1})
        self.acq.bind(('s',1,7),0.)
        self.acq.observe(self.world,self.frame,7,reply,None,self.io,100.,0.)
        self.assertEqual(self.events,[('key','shift')])

    def test_entry_centering_uses_pitch_counts_without_resetting_lead_or_lock(self):
        # Free-look handoff, Libertad 455 and Napoli at the same UI scale.
        for w,h in ((1536,867),(1600,900),(1920,1080),(1024,768),(1280,800),(3840,2160)):
            for sign in (-1,1):
                with self.subTest(w=w,h=h,sign=sign):
                    self.setUp()
                    self.frame['components']['global']['stage'][0]['data'].update(width=w,height=h)
                    self.camera.update(isBinocular=False,frustumAngle=.6981317008*w/h)
                    self.acq.observe(self.world,self.frame,7,self.reply(w/2+10,h/2+sign*6.18*h/867),
                        NS(target_id=7,semantics_verified=True),self.io,100.,0.)
                    self.assertEqual(self.acq.route,'track_wide')
                    for i in range(1,20):self.acq.tick(self.io,i*.01)
                    moves=[e for e in self.events if e[0]=='move']
                    self.assertEqual(sum(e[1] for e in moves),0)
                    self.assertEqual(sum(e[2] for e in moves),sign*5)
                    self.assertEqual([e for e in self.events if e[0]=='key'],[('key','shift')])
                    self.assertEqual(self.events[-1],('key','shift'))
                    self.assertLess(abs(self.acq._entry['y']*867),.7)

    def test_wide_sweep_corrects_confirmed_vertical_residual_once_and_opens_on_completion(self):
        from math import tan
        from wows_autopilot.camera_response import wide_focal
        self.camera.update(isBinocular=False,frustumAngle=1.24)
        self.acq.observe(self.world,self.frame,7,self.reply(1400),None,self.io,100.,0.)
        stroke=self.acq.trajectory
        focal=wide_focal((1920,1080),1.24)
        for i in range(1,90):
            now=i*.01
            if i in (12,17,22):
                x=960+focal*tan((round(stroke.goal[0])-stroke.sent[0])*.001146)
                y=540+focal*tan((-5-stroke.sent[1])*.001187)
                self.acq.observe(self.world,self.frame,7,self.reply(x,y,100+now,i),None,self.io,100+now,now)
            self.acq.tick(self.io,now)
        self.assertEqual(sum(e[2] for e in self.events if e[0]=='move'),-5)
        self.assertEqual([e for e in self.events if e[0]=='key'],[('key','shift')])

    def test_projection_auto_lock_prevents_toggle_before_full_frame_ack(self):
        prior=NS(target_id=8,semantics_verified=True)
        self.acq.observe(self.world,self.frame,7,self.reply(960,540),prior,self.io,100.,0.)
        reply=self.reply(960,540,100.4,2)
        reply['projection']['target_reference']=dict(state='observed',target_ui_id=7,target={'flags':1})
        self.acq.observe(self.world,self.frame,7,reply,prior,self.io,100.4,.4)
        self.assertEqual(self.events,[])
        self.assertFalse(self.acq.x_sent)

    def test_foreign_lock_cleared_reacquires_once_only_on_confirmed_empty_frame(self):
        self.frame.update(own_ship={'teamId':0},visible_ships=[dict(uiId=i,teamId=1,alive=1) for i in (7,8)])
        entities={'7':{'target':{'flags':0}},'8':{'target':{'flags':1}}}
        self.frame['components']['visible_entities']=entities
        prior=NS(target_id=8,semantics_verified=True)
        for seq,t in enumerate((0.,.4,.8,.9,1.2,1.8),1):
            self.world.sequence=seq
            if seq==3:entities['8']['target'].clear()
            if seq==4:entities['8']['target']['flags']=0
            self.acq.observe(self.world,self.frame,7,self.reply(960,540,100+t,seq),
                             prior if seq<3 else None,self.io,100+t,t)
            if seq==3:self.assertEqual(self.events,[('key','x')])
        self.assertEqual(self.events,[('key','x'),('key','x')])

    def setUp(self):
        self.camera={'isBinocular':True,'isAnimating':False,'frustumAngle':.138,'yaw':0.}
        self.frame={'components':{'global':{'camera':[{'data':self.camera}],
            'stage':[{'data':{'width':1920,'height':1080}}]}}}
        self.target=NS(entity_id=7,screen_xy=(2200.,540.))
        self.world=NS(source_session='s',battle_serial=1,sequence=1,ships=[self.target])
        self.events=[]
        self.io=NS(key_pulse=lambda key:self.events.append(('key',key)),
                   aim_step=lambda x,y:self.events.append(('move',x,y)))
        self.acq=TargetAcquisition({}, {'mode':'wide','axes':{'x':{'radians_per_count':.001146},
            'y':{'radians_per_count':.001187}}},.138,scope_camera_reference={'schema':1,'mode':'binocular',
                'reference_stage_ui':[1920,1080],'reference_fov':.138,'pixels_per_count':[1.,.5]})

    def test_watch_exits_scope_once_uses_short_wrap_and_never_locks(self):
        for i in range(2):
            self.acq.watch_bearing(self.camera,350,self.io,i*.1,i)
        self.assertEqual(self.events,[('key','shift')])
        self.camera['isBinocular']=False
        for i in range(2,75):
            self.acq.watch_bearing(self.camera,350,self.io,.2+i*.01,i)
        self.assertEqual([e for e in self.events if e[0]=='key'],[('key','shift')])
        self.assertAlmostEqual(sum(e[1] for e in self.events if e[0]=='move'),-152,delta=1)
        self.assertFalse(any(e[2] for e in self.events if e[0]=='move'))
        self.assertIsNone(self.acq.trajectory.key)
        self.acq.watch_bearing(self.camera,2,self.io,1.6,80)
        self.assertIsNone(self.acq.trajectory.key)
        self.acq.watch_bearing(self.camera,175,self.io,1.7,81)
        self.assertIsNotNone(self.acq.trajectory.key)
        self.acq.bind(('s',1,7),1.71)
        self.assertIsNone(self.acq.trajectory.key)

    def reply(self,x=2200,y=540,clock=100.,seq=1):
        return {'context':('s',1,7),'projection_tick':seq,'projected_at_game_clock':clock,
                'projection':{'points':[{'name':'body','screen':{'behindCamera':False,'position':{'x':x,'y':y}}}]}}

    def test_close_locked_target_with_marker_above_scope_is_not_toggled_off(self):
        # Live battle 6: Bismarck at 1.8 km, marker above the scope top, lock held -> no X (X would unlock).
        self.target.screen_xy=(964.,-120.)
        lock=NS(target_id=7,semantics_verified=True)
        self.assertTrue(self.acq.observe(self.world,self.frame,7,self.reply(964,542),lock,self.io,100.,0.))
        self.assertEqual(self.events,[])

    def test_held_lock_never_pressed_again_in_scope(self):
        self.target.screen_xy=(964.,1300.)  # marker below the frame: strict and relaxed tests both fail
        lock=NS(target_id=7,semantics_verified=True)
        for n in range(8):
            self.acq.observe(self.world,self.frame,7,self.reply(964,542,100+n*.1,n+1),lock,self.io,100+n*.1,n*.1)
            self.acq.tick(self.io,n*.1)
        self.assertNotIn(('key','x'),self.events)

    def hull(self,x=2200,y=540,clock=100.,seq=1):
        reply=self.reply(x,y,clock,seq)
        for name,dx,dy in [('bow',100,0),('stern',-100,0),('superstructure',0,-70),('waterline_belt',0,25)]:
            reply['projection']['points'].append(dict(name=name,screen=dict(behindCamera=False,
                position=dict(x=x+dx,y=y+dy))))
        return reply

    def lost_hull(self):
        self.acq.observe(self.world,self.frame,7,self.hull(clock=99.),None,self.io,99.,-1.)
        self.assertEqual(self.events,[('key','shift')])
        self.events.clear()
        self.camera.update(isBinocular=False,frustumAngle=1.24)
        self.world.sequence+=1
        self.frame.update(own_ship={'teamId':0},visible_ships=[dict(uiId=7,teamId=1,alive=1)])
        self.frame['components']['visible_entities']={'7':{'target':{'flags':0}}}

    def test_recover_centered_unlocked_target_only_after_new_lock_evidence(self):
        self.lost_hull()
        self.acq.observe(self.world,self.frame,7,self.reply(960,540),None,self.io,100.,0.)
        self.assertEqual(self.events,[('key','x')])
        self.acq.observe(self.world,self.frame,7,self.reply(960,540,100.5,2),None,self.io,100.5,.5)
        self.assertEqual(self.events,[('key','x')])
        self.world.sequence+=1
        self.acq.observe(self.world,self.frame,7,self.reply(960,540,100.6,3),
                         NS(target_id=7,semantics_verified=True),self.io,100.6,.6)
        self.assertEqual(self.events,[('key','x'),('key','shift')])

    def test_single_missing_or_displaced_point_never_closes_scope(self):
        lock=NS(target_id=7,semantics_verified=True)
        for i in range(6):
            t=i*.5
            self.world.sequence+=1
            reply=self.reply(clock=100+t)
            if i%2:reply['projection']['points'][0].pop('screen')
            self.acq.observe(self.world,self.frame,7,reply,lock,self.io,100+t,t)
        self.assertEqual(self.events,[])
        self.acq.observe(self.world,self.frame,7,self.hull(clock=103.),lock,self.io,103.,3.)
        self.assertEqual(self.events,[('key','shift')])

    def test_visible_fragment_keeps_confirmed_lock_inside_scope(self):
        lock=NS(target_id=7,semantics_verified=True)
        for x,y in [(1980,540),(970,1110)]:
            self.assertTrue(self.acq.observe(self.world,self.frame,7,self.hull(x,y),lock,self.io,100.,0.))
        self.assertEqual(self.events,[])

    def test_moving_hull_contains_the_wide_reticle_with_nonzero_residual(self):
        # Enigheten, 1570, original stage offsets. The requested scope
        # can already contain the whole ship despite nonzero bearing.
        self.lost_hull()
        self.acq._miss['corrected']=True
        reply=self.hull(clock=100.1)
        offsets={'body':(-1.36,-.406),'bow':(-7.889,-.066),'stern':(5.004,-.498),
                 'superstructure':(-1.36,-2.209),'waterline_belt':(-1.36,.238)}
        for p in reply['projection']['points']:
            x,y=offsets[p['name']]
            p['screen']['position']=dict(x=960+x,y=540+y)
        self.acq.observe(self.world,self.frame,7,reply,None,self.io,100.1,.1)
        self.assertEqual(self.events,[('key','x')])
        self.acq.observe(self.world,self.frame,7,reply,None,self.io,100.2,.2)
        self.assertEqual(self.events,[('key','x')])
        self.world.sequence+=1
        self.acq.observe(self.world,self.frame,7,reply,NS(semantics_verified=True,target_id=7),
                         self.io,100.22,.22)
        self.assertEqual(self.events,[('key','x'),('key','shift')])

    def test_kriti_missing_ack_cannot_reopen_scope_or_repeat_x(self):
        from wows_autopilot.target_acquisition import TargetLockTimeout
        self.lost_hull()
        for i,t in enumerate([0.,.19,.5,1.]):
            self.world.sequence=556+i
            self.acq.observe(self.world,self.frame,7,self.reply(960,540,100+t,i),None,self.io,100+t,t)
        with self.assertRaisesRegex(TargetLockTimeout,'acknowledgment'):
            self.acq.observe(self.world,self.frame,7,self.reply(960,540,101.5,5),None,self.io,101.5,1.5)
        self.assertEqual(self.events,[('key','x')])

    def test_close_verified_lock_retains_view_when_marker_leaves_scope(self):
        from math import radians,sin,cos
        from wows_autopilot.target_acquisition import locked_target_in_view
        self.target.distance_km=1.09
        self.target.metric_xz_km=(sin(radians(88.4)),cos(radians(88.4)))
        self.world.ships=[NS(own=True,entity_id=1,metric_xz_km=(0.,0.)),self.target]
        self.camera['yaw']=radians(84)
        self.target.screen_xy=None
        lock=NS(target_id=7,semantics_verified=True)
        self.assertTrue(self.acq.observe(self.world,self.frame,7,self.reply(),lock,self.io,100.,0.))
        self.assertEqual(self.events,[])
        self.camera['yaw']=radians(20)
        self.assertFalse(locked_target_in_view(self.world,self.frame,7))
        self.camera['yaw']=radians(84)
        self.target.distance_km=8.
        self.assertFalse(locked_target_in_view(self.world,self.frame,7))

    def test_same_framing_cannot_reopen_even_after_reset_but_target_switch_can(self):
        self.camera.update(isBinocular=False,frustumAngle=1.24)
        self.acq.observe(self.world,self.frame,7,self.reply(960,540),None,self.io,100.,0.)
        self.camera.update(isBinocular=True,frustumAngle=.138)
        self.world.sequence+=1
        self.acq.observe(self.world,self.frame,7,self.hull(clock=101.),None,self.io,101.,1.)
        self.assertEqual(self.events,[('key','shift')]*2)
        self.camera.update(isBinocular=False,frustumAngle=1.24)
        for t in (2.,3.,12.):
            self.acq.reset()
            self.world.sequence+=1
            self.acq.observe(self.world,self.frame,7,self.reply(960,540,100+t),None,self.io,100+t,t)
        self.assertEqual(self.events,[('key','shift')]*2)
        reply=self.reply(960,540,113.);reply['context']=('s',1,8)
        self.acq.observe(self.world,self.frame,8,reply,None,self.io,113.,13.)
        self.assertEqual(self.events,[('key','shift')]*3)

    def test_retry_stroke_cannot_open_scope_before_corrected_projection(self):
        self.lost_hull()
        self.acq.observe(self.world,self.frame,7,self.reply(995,540),None,self.io,100.,0.)
        for i in range(1,65):self.acq.tick(self.io,i*.01)
        self.assertTrue(any(e[0]=='move' for e in self.events))
        self.assertFalse(any(e[0]=='key' for e in self.events))
        lock=NS(target_id=7,semantics_verified=True)
        self.acq.observe(self.world,self.frame,7,self.reply(960,540,100.7),lock,self.io,100.7,.7)
        self.assertEqual(self.events[-1],('key','shift'))

    def test_stroke_with_contradictory_observation_does_not_toggle(self):
        self.camera.update(isBinocular=False,frustumAngle=1.24)
        self.acq.observe(self.world,self.frame,7,self.reply(1400),None,self.io,100.,0.)
        for i in range(1,80):
            t=i*.01
            if i==32:self.acq.observe(self.world,self.frame,7,self.reply(1400,540,100+t,2),None,self.io,100+t,t)
            self.acq.tick(self.io,t)
        self.assertFalse(any(e[0]=='key' for e in self.events))
        self.acq.observe(self.world,self.frame,7,self.reply(960,540,100.9,3),None,self.io,100.9,.9)
        self.assertEqual(self.events[-1],('key','shift'))

    def test_stroke_delayed_midpoint_sample_does_not_require_an_extra_frame(self):
        self.camera.update(isBinocular=False,frustumAngle=1.24)
        self.acq.observe(self.world,self.frame,7,self.reply(1400),None,self.io,100.,0.)
        for i in range(1,90):
            t=i*.01
            if i==19:
                # This image was taken at start, before the cursor moved.
                self.acq.observe(self.world,self.frame,7,self.reply(1400,540,100.001,2),None,self.io,100+t,t)
            self.acq.tick(self.io,t)
        self.assertEqual([e for e in self.events if e[0]=='key'],[('key','shift')])

    def test_wide_stroke_finishes_smoothly_then_opens_scope(self):
        self.camera.update(isBinocular=False,frustumAngle=1.24)
        self.target.screen_xy=(1400.,540.)
        self.acq.observe(self.world,self.frame,7,self.reply(1400),None,self.io,100.,0.)
        self.assertEqual(self.events,[])
        for n in range(1,70):self.acq.tick(self.io,n*.01)
        self.assertGreater(len([e for e in self.events if e[0]=='move']),10)
        self.assertEqual(self.events[-1],('key','shift'))
        self.assertTrue(self.acq.zoom['desired'])

    def test_faroe_zoom_transition_outlier_uses_world_bearing_without_pitch(self):
        from math import radians,sin,cos
        self.camera.update(isBinocular=False,frustumAngle=1.24,yaw=radians(224))
        self.target.metric_xz_km=(sin(radians(326)),cos(radians(326)))
        self.world.ships=[NS(own=True,entity_id=1,metric_xz_km=(0.,0.)),self.target]
        self.acq.observe(self.world,self.frame,7,self.reply(2162233.75,127773.),None,self.io,100.,0.)
        self.assertEqual(self.acq.route,'turn_wide')
        self.assertEqual(self.acq.trajectory.goal[1],0.)
        self.assertAlmostEqual(self.acq.trajectory.goal[0],radians(102)/.001146)
        self.assertFalse(self.events)

    def test_target_change_discards_old_stroke(self):
        self.camera.update(isBinocular=False,frustumAngle=1.24)
        self.acq.observe(self.world,self.frame,7,self.reply(1400),None,self.io,100.,0.)
        self.acq.bind(('s',1,8),.1)
        self.acq.tick(self.io,.2)
        self.assertEqual(self.events,[])
        self.assertIsNone(self.acq.trajectory.key)

    def test_stale_projection_cannot_refresh_input_watchdog(self):
        self.assertFalse(self.acq.observe(self.world,self.frame,7,self.reply(),None,self.io,100.3,.3))
        self.assertEqual(self.events,[])

    def test_delayed_close_confirmation_survives_target_change_and_uses_new_frame(self):
        self.acq.return_to_wide(self.camera,self.io,0.,'reload',412)
        self.acq.reset()
        self.acq.return_to_wide(self.camera,self.io,2.1,'reload',412)
        self.assertEqual(self.events,[('key','shift')])
        self.camera.update(isBinocular=False,isAnimating=True)
        self.acq.return_to_wide(self.camera,self.io,2.2,'reload',413)
        self.camera.update(isBinocular=True,isAnimating=False)
        self.acq.return_to_wide(self.camera,self.io,2.3,'reload',417)
        self.assertEqual(self.events,[('key','shift'),('key','shift')])
        self.camera['isBinocular']=False
        self.assertTrue(self.acq.return_to_wide(self.camera,self.io,2.4,'reload',418))

    def test_scope_waits_for_lock_without_body_centering_stroke(self):
        self.target.screen_xy=(964.,542.)
        for n in range(3):
            self.assertFalse(self.acq.observe(self.world,self.frame,7,self.reply(964,542,100+n*.1,n+1),
                None,self.io,100+n*.1,n*.1))
            self.acq.tick(self.io,n*.1)
        self.assertEqual(self.events,[])
        lock=NS(target_id=7,semantics_verified=True)
        self.assertTrue(self.acq.observe(self.world,self.frame,7,self.reply(964,542,100.3,4),
            lock,self.io,100.3,.3))
        self.acq.tick(self.io,.4)
        self.assertEqual(self.events,[])

    def test_scope_lock_fallback_is_one_key_and_never_a_mouse_stroke(self):
        self.target.screen_xy=(964.,542.)
        for n in range(8):
            self.acq.observe(self.world,self.frame,7,self.reply(964,542,100+n*.1,n+1),
                None,self.io,100+n*.1,n*.1)
            self.acq.tick(self.io,n*.1)
        self.assertEqual(self.events,[('key','x')])
        with self.assertRaisesRegex(ValueError,'lock not confirmed'):
            self.acq.observe(self.world,self.frame,7,self.reply(964,542,102.4,9),None,self.io,102.4,2.4)

    def test_new_target_far_inside_scope_gets_one_smooth_body_capture_then_lock(self):
        self.target.screen_xy=(1590.,624.)  # 630px offset, analogous to181448 DD switch.
        self.acq.observe(self.world,self.frame,7,self.reply(1590,624),None,self.io,100.,0.)
        self.assertEqual(self.acq.route,'scope_body_capture')
        self.assertEqual(self.events,[])
        for n in range(1,140):
            self.acq.tick(self.io,n*.01)
            if n%10==0:
                # Fresh observations keep one immutable destination, not a
                # repeated body correction as the ship moves during capture.
                self.acq.observe(self.world,self.frame,7,self.reply(1540,620,100+n*.01,n+1),
                    None,self.io,100+n*.01,n*.01)
        moves=[e for e in self.events if e[0]=='move']
        self.assertGreater(len(moves),10)
        self.assertEqual(tuple(sum(e[i+1] for e in moves) for i in (0,1)),(630,168))
        self.assertEqual(sum(e.get('route')=='scope_body_capture' for e in self.acq.events),1)
        lock=NS(target_id=7,semantics_verified=True)
        before=len(self.events)
        self.assertTrue(self.acq.observe(self.world,self.frame,7,self.reply(1540,620,101.5,150),lock,self.io,101.5,1.5))
        self.acq.tick(self.io,1.6)
        self.assertEqual(len(self.events),before)

    def test_scope_capture_requires_reviewed_gain_and_known_magnification(self):
        for change in ('missing','zoom'):
            self.setUp();self.target.screen_xy=(1590.,624.)
            if change=='missing':self.acq.scope_camera_reference=None
            else:self.camera['frustumAngle']=.2
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.acq.observe(self.world,self.frame,7,self.reply(1590,624),None,self.io,100.,0.)
            self.assertEqual(self.events,[])

    def test_reload_wide_closes_once_and_does_not_auto_open_after_stroke(self):
        self.acq.observe_wide(self.world,self.frame,7,None,self.io,100.,0.)
        self.acq.observe_wide(self.world,self.frame,7,None,self.io,100.1,.1)
        self.assertEqual(self.events,[('key','shift')])
        self.camera.update(isBinocular=False,frustumAngle=1.24)
        self.target.screen_xy=(1400.,540.)
        self.acq.observe_wide(self.world,self.frame,7,self.reply(1400,540,100.2,2),self.io,100.2,.2)
        for n in range(21,90):self.acq.tick(self.io,n*.01)
        self.assertGreater(len([e for e in self.events if e[0]=='move']),5)
        self.assertEqual([e for e in self.events if e[0]=='key'],[('key','shift')])

    def test_reload_coarse_deadband_and_review_cadence(self):
        self.camera.update(isBinocular=False,frustumAngle=1.24)
        self.acq.observe_wide(self.world,self.frame,7,self.reply(1010,555),self.io,100.,0.)
        self.assertIsNone(self.acq.trajectory.key)
        self.acq.observe_wide(self.world,self.frame,7,self.reply(1400,540,100.1,2),self.io,100.1,.1)
        self.assertIsNone(self.acq.trajectory.key)
        self.acq.observe_wide(self.world,self.frame,7,self.reply(1400,540,100.8,3),self.io,100.8,.8)
        self.assertIsNotNone(self.acq.trajectory.key)

    def test_last_reload_pitch_stroke_leaves_zoom_and_yaw_alone(self):
        self.camera.update(isBinocular=False,frustumAngle=1.24)
        self.acq.observe_wide(self.world,self.frame,7,self.reply(990,532),self.io,100.,0.,True)
        for i in range(1,40):self.acq.tick(self.io,i*.01)
        self.assertTrue(all(e[0]=='move' and e[1]==0 for e in self.events))
        self.assertLess(sum(e[2] for e in self.events),0)
        self.acq.observe(self.world,self.frame,7,self.reply(990,540,100.5,2),None,self.io,100.5,.5)
        self.assertEqual(self.events[-1],('key','shift'))

    def test_reload_tracking_has_no_twenty_second_acquisition_timeout(self):
        self.camera.update(isBinocular=False,frustumAngle=1.24)
        self.acq.bind(('s',1,7),0.)
        self.acq.observe_wide(self.world,self.frame,7,self.reply(960,540,125.,2),self.io,125.,25.)
        self.assertEqual(self.events,[])

    def test_loading_centers_target_outside_next_scope_capture_without_zoom(self):
        self.camera.update(isBinocular=False,frustumAngle=1.24)
        self.acq.observe_wide(self.world,self.frame,7,self.reply(1050,540),self.io,100.,0.)
        self.assertEqual(self.acq.route,'reload_wide_track')
        for i in range(70):self.acq.tick(self.io,i*.01)
        self.assertTrue(any(e[0]=='move' for e in self.events))
        self.assertFalse(any(e[0]=='key' for e in self.events))

    def test_mark_requires_observed_wide_capture_of_same_target_after_stroke(self):
        self.camera.update(isBinocular=False,frustumAngle=1.24)
        self.acq.observe_wide(self.world,self.frame,7,self.reply(1050,540),self.io,100.,0.)
        self.assertFalse(self.acq.wide_mark_ready(self.world,self.frame,7,100.))
        for i in range(70):self.acq.tick(self.io,i*.01)
        self.assertFalse(self.acq.wide_mark_ready(self.world,self.frame,7,100.7))
        self.acq.observe_wide(self.world,self.frame,7,self.reply(964,542,100.8,2),self.io,100.8,.8)
        self.assertTrue(self.acq.wide_mark_ready(self.world,self.frame,7,100.81))
        self.assertFalse(self.acq.wide_mark_ready(self.world,self.frame,8,100.81))
        self.assertFalse(self.acq.wide_mark_ready(self.world,self.frame,7,101.8))
        self.camera['isBinocular']=True
        self.assertFalse(self.acq.wide_mark_ready(self.world,self.frame,7,100.81))
