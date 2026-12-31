"""Measured FOV receipts, per-step framing and input ownership. Fake IO only."""
from copy import deepcopy
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock
from math import atan, tan
from tests import test_runtime_viewport as viewport
from wows_autopilot.scope_steps import ScopeSteps,framing
from wows_autopilot.windows_input import BoundedInput
from tests.test_windows_input import FakeBackend,Clock


def fixture(trial=False,*,client=None,scale=None):
    if client is not None:
        w,h=client
        stage=(round(w/scale),round(h/scale),scale)
        rt,f,ref=viewport.RuntimeViewportTests().fixture(client,stage)
        f['components']['global']['stage'][0]['data'].update(widthNotScaled=w,heightNotScaled=h)
    else:rt,f,ref=viewport.RuntimeViewportTests().fixture()
    f.update(session='one',battle_serial=1,game_clock=50.)
    rt.lens=ScopeSteps(trial)
    rt.actor.pending=rt.actor.candidate=None
    rt.actor.shots=[]
    rt.actor.moving=False
    rt.actor.cadence.vertical_ratios=Mock()
    rt.actor.set_release_blocker=Mock()
    rt.actor.core=NS(models={},visibility=None)
    rt.frame=f
    rt.world=NS(ships=[],sequence=f['sequence'],game_clock=50.)
    rt.acquisition=Mock()
    rt.exchange=NS(pending={'id':123})
    rt.input_handoff=None
    rt._operator_helm_only=rt._waiting_for_new_lease=False
    if client is None:rt._observe_viewport(f)
    return rt,f['components']['global']['camera'][0]['data'],ref


def observe(rt,cam,angle,dt=.35):
    rt.frame['sequence']+=1
    rt.world.sequence=rt.frame['sequence']
    rt.frame['game_clock']+=dt
    rt.world.game_clock=rt.frame['game_clock']
    cam['frustumAngle']=angle
    rt._observe_viewport(rt.frame)


class ScopeStepTests(TestCase):
    def test_cold_first_entry_is_unknown_until_observed_relative_to_maximum(self):
        for level in (1,2):
            rt,cam,ref=fixture()
            rt.lens.clear()
            rt._scope_response_signature=None
            io=Mock()
            target=NS(entity_id=55)
            a=ref['reference_fov']
            angles=[a,1.36*a,1.83*a]
            for k in range(level,0,-1):
                observe(rt,cam,angles[k])
                self.assertIsNone(rt.lens.level)
                self.assertTrue(rt.lens.adjust(rt,io,target,rt.world.game_clock,cam))
                self.assertEqual(io.scope_notch.call_args.args[0],1)
            observe(rt,cam,a)
            self.assertEqual(rt.lens.level,0)
            self.assertEqual(rt.lens.fov,{j:angles[j]for j in range(level+1)})
            self.assertEqual(io.scope_notch.call_count,level)
            cam['isBinocular']=False;observe(rt,cam,1.24)
            cam['isBinocular']=True;observe(rt,cam,a)
            self.assertFalse(rt.lens.adjust(rt,io,target,rt.world.game_clock,cam))
            self.assertEqual(io.scope_notch.call_count,level)

    def test_retained_lens_recognition_scales_identically_with_and_without_wide_history(self):
        from math import radians
        for w,h,s in ((1600,900,1.),(1920,1083,1.25),(2400,1350,1.25),(1280,960,1.5),
                      (2560,1600,1.25),(3840,2160,2.),(1366,768,1.25),(1920,1080,1.)):
            expected=None
            for wide in (True,False):
                with self.subTest(size=(w,h),scale=s,prior_wide=wide):
                    rt,cam,ref=fixture(client=(w,h),scale=s)
                    io=Mock()
                    if wide:
                        cam.update(isBinocular=False,isTactical=False,observing=False)
                        observe(rt,cam,radians(40)*w/h)
                    base=ref['reference_fov']*w/h*9/16
                    cam['isBinocular']=True
                    for gain in (1.85,1.38):
                        observe(rt,cam,base*gain)
                        self.assertIsNone(rt.lens.level)
                        self.assertTrue(rt.lens.adjust(rt,io,NS(entity_id=81),rt.world.game_clock,cam))
                    observe(rt,cam,base)
                    self.assertEqual(rt.lens.level,0)
                    self.assertEqual(io.scope_notch.call_count,2)
                    if expected is None:expected=rt.actor.cadence.reference_scale
                    bound=rt.actor.cadence.tolerance*tan(base/2)
                    for gain in (1.38,1.85,1.38,1.):
                        observe(rt,cam,base*gain)
                        self.assertLessEqual(rt.actor.cadence.tolerance*tan(base*gain/2),bound+1.e-6)
                    for value,original in zip(rt.actor.cadence.reference_scale,expected):
                        self.assertAlmostEqual(value,original,places=8)

    def test_retained_level_and_change_during_the_same_opening(self):
        rt,cam,ref=fixture()
        a=ref['reference_fov']
        target=NS(entity_id=73,parameter_id=1,map_xy=(.5,.25),map_velocity_xy=(.002,0),heading_degrees=90.)
        rt.world.ships=[NS(own=True,map_xy=(.5,.5))]
        rt.world.map_width_km=rt.world.map_height_km=40.
        rt.actor.core.visibility=NS(ranges=[1.,20.],flight_seconds=[1.,20.])
        io=Mock()
        lens=rt.lens
        self.assertEqual(lens.level,0)
        self.assertTrue(lens.adjust(rt,io,target,50.,cam))
        io.scope_notch.assert_called_once_with(-1,1,73,a)
        self.assertIsNone(rt.exchange.pending)
        observe(rt,cam,a,.1)
        self.assertTrue(lens.adjust(rt,io,target,50.1,cam))
        io.scope_notch.assert_called_once()
        observe(rt,cam,1.42*a)
        self.assertEqual(lens.level,1)
        self.assertLess(rt.actor.cadence.tolerance,4.)
        self.assertLessEqual(rt.actor.cadence.tolerance*tan(cam['frustumAngle']/2),4*tan(a/2)+1.e-8)
        one=rt.acquisition.scope_response
        self.assertNotEqual(one[2],tuple(ref['pixels_per_count']))
        self.assertEqual(one[2],rt.actor.cadence.reference_scale)
        self.assertFalse(lens.adjust(rt,io,target,50.45,cam))
        target.map_velocity_xy=(.0027,0)
        observe(rt,cam,1.42*a)
        self.assertTrue(lens.adjust(rt,io,target,50.8,cam))
        self.assertEqual(lens.pending[1],2)
        observe(rt,cam,1.9*a)
        self.assertEqual(lens.level,2)
        cam['isBinocular']=False
        observe(rt,cam,1.24)
        cam['isBinocular']=True
        observe(rt,cam,1.9*a)
        self.assertEqual((lens.episode,lens.level),(2,2))
        self.assertFalse(lens.adjust(rt,io,target,51.85,cam))
        self.assertEqual(io.scope_notch.call_count,2)
        target.map_velocity_xy=(0.,0.)
        observe(rt,cam,1.9*a)
        self.assertTrue(lens.adjust(rt,io,target,52.2,cam))
        self.assertEqual(io.scope_notch.call_args.args[0],2)
        observe(rt,cam,1.42*a)
        self.assertEqual(lens.level,1)
        self.assertEqual(rt.acquisition.scope_response,one)
        self.assertTrue(lens.adjust(rt,io,target,52.55,cam))
        self.assertEqual(io.scope_notch.call_args.args[0],1)
        observe(rt,cam,a)
        self.assertEqual(lens.level,0)
        self.assertFalse(lens.adjust(rt,io,target,52.9,cam))

    def test_previous_projection_and_different_camera_cannot_confirm_a_step(self):
        rt,cam,ref=fixture(True)
        a=ref['reference_fov']
        lens=rt.lens
        lens.pending=(0,1,50.,rt.world.sequence)
        lens.armed_at=50.
        reply={'game_clock':50.2,'projection':{'target_reference':{'camera':deepcopy(cam)}}}
        self.assertFalse(lens.changed_after(reply))
        observe(rt,cam,1.4*a)
        self.assertFalse(lens.changed_after(reply))
        reply['projection']['target_reference']['camera']=cam
        reply['game_clock']=49.99
        self.assertFalse(lens.changed_after(reply))
        reply['game_clock']=50.45
        self.assertTrue(lens.changed_after(reply))
        cam['isAnimating']=True
        self.assertFalse(lens.changed_after(reply))

    def test_no_ack_does_not_repeat_or_learn_an_unrequested_step(self):
        rt,cam,ref=fixture(True)
        lens=rt.lens;io=Mock();target=NS(entity_id=73)
        lens.pending=(0,1,50.,rt.world.sequence)
        observe(rt,cam,ref['reference_fov'],1.65)
        self.assertTrue(lens.disabled)
        self.assertFalse(lens.adjust(rt,io,target,51.65,cam))
        io.scope_notch.assert_not_called()
        observe(rt,cam,ref['reference_fov']*2.5)
        self.assertEqual(set(lens.fov),{0})
        rt.actor.set_release_blocker.assert_called_with('lens','unverified binocular field')

    def test_transverse_lead_uses_shell_time_and_hysteresis_without_a_class_rule(self):
        target=NS(entity_id=1,parameter_id=2,map_xy=(.5,.25),map_velocity_xy=(.003,0))
        world=NS(ships=[NS(own=True,map_xy=(.5,.5))],map_width_km=40.,map_height_km=40.)
        core=NS(visibility=NS(ranges=[1.,15.],flight_seconds=[1.,15.]),
                models={2:NS(dimensions=NS(length=140.,beam=14.))})
        g=framing(world,target,core)
        self.assertGreater(g['leadKm'],1.2)
        lens=ScopeSteps()
        lens.fov={0:.14,1:.19,2:.31}
        lens.level=0
        self.assertEqual(lens.desired(g,1),2)
        lens.level=1;lens.opened=True;lens.subject=1
        self.assertEqual(lens.desired({'angle':.061},1),1)
        target.map_velocity_xy=(0,-.001)
        self.assertEqual(lens.desired(framing(world,target,core),1),0)

    def test_partial_hull_clipping_is_not_a_reason_to_change_magnification(self):
        from wows_autopilot.scope_steps import visible_fraction
        for base in (.105,.137713209,.172):
            lens=ScopeSteps()
            lens.fov={0:base,1:base*1.315,2:base*1.8}
            lens.level=0
            lens.opened=True
            lens.subject=7
            edge=tan(base/2)
            for side in (-1,1):
                def sample(fraction):
                    left=edge*(1-.32*fraction)
                    right=left+.32*edge
                    bounds=tuple(sorted([atan(side*left),atan(side*right)]))
                    return dict(angle=max(map(abs,bounds)),edges=bounds,can_narrow=True)
                lens.level=0
                for fraction in (.99,.7,.5,.26):
                    self.assertAlmostEqual(visible_fraction(sample(fraction),base),fraction)
                    self.assertEqual(lens.desired(sample(fraction),7),0)
                self.assertEqual(lens.desired(sample(.24),7),1)
                lens.level=1
                self.assertEqual(lens.desired(sample(.64),7),1)
                self.assertEqual(lens.desired(sample(.76),7),0)
                self.assertEqual(lens.desired(sample(.3),8,entering=True),0)
                self.assertEqual(lens.desired(dict(sample(.98),can_narrow=False),7),1)

    def test_missing_velocity_can_widen_but_cannot_cancel_known_lateral_lead(self):
        # Live frames 449/450, Hawke. A brief marker-only observation
        # restored maximum zoom despite a 413 m lead on the next read.
        lens=ScopeSteps()
        lens.fov={0:.1377132092,1:.1811163130,2:.24751}
        lens.opened=True
        lens.level=1
        lens.subject=41401
        lost=dict(angle=.02759,leadKm=0.,predictor='marker',can_narrow=False)
        self.assertEqual(lens.desired(lost,41401),1)
        self.assertEqual(lens.desired(dict(lost,angle=.099),41401),2)
        self.assertEqual(lens.desired(dict(lost,angle=.07087,predictor='continuous',can_narrow=True),41401),1)
        self.assertEqual(lens.desired(dict(lost,predictor='continuous',can_narrow=True),41401),0)
        self.assertEqual(lens.desired(lost,41402,entering=True),0)

    def test_only_diagnostic_combines_post_shot_and_target_switch_trials(self):
        rt,cam,ref=fixture(True)
        lens=rt.lens
        lens.fov={0:.14,1:.19,2:.26}
        first=NS(entity_id=9)
        self.assertEqual(lens.prepare(rt,first,cam),1)
        rt.world.sequence+=1
        lens.proof=(rt.world.sequence,0)
        self.assertEqual(lens.prepare(rt,first,cam),1)
        rt.world.sequence+=1
        rt.world.game_clock+=15
        rt.actor.shots=[dict(input_sequence_complete=True,target_id=9) for _ in range(3)]
        self.assertEqual(lens.prepare(rt,first,cam),1)  # clicks alone are not a shot
        for shot in rt.actor.shots:shot['reload_transition_verified']=True
        rt.world.sequence+=1
        self.assertEqual(lens.prepare(rt,first,cam),0)
        second=NS(entity_id=10)
        self.assertEqual(lens.prepare(rt,second,cam),2)
        rt.world.game_clock+=15
        rt.world.sequence+=1
        rt.actor.shots.extend([dict(input_sequence_complete=False)]*4)
        self.assertEqual(lens.prepare(rt,second,cam),2)

    def test_frame_705_exit_then_retarget_cannot_use_the_still_scoped_camera(self):
        from wows_autopilot.target_acquisition import TargetAcquisition
        rt,cam,ref=fixture(True)
        rt.world.sequence=rt.frame['sequence']=705
        rt.world.game_clock=rt.frame['game_clock']=483.219
        a=ref['reference_fov']
        lens=rt.lens
        lens.fov.update({1:1.315*a,2:1.797*a})
        lens.level=2
        cam['frustumAngle']=lens.fov[2]
        rt.acquisition=TargetAcquisition.__new__(TargetAcquisition)
        rt.acquisition.zoom=dict(desired=False,at=483.307,frame=705)
        rt.clock=lambda:483.416
        io=Mock()
        lens.request=1
        lens.prepared=(705,38455,None)
        self.assertTrue(lens.adjust(rt,io,NS(entity_id=38455),483.416,cam))
        self.assertIsNone(lens.pending)
        io.scope_notch.assert_not_called()

    def test_closed_scope_discards_interrupted_step_and_rechecks_on_next_open(self):
        rt,cam,ref=fixture(True)
        lens=rt.lens
        a=ref['reference_fov']
        lens.fov.update({1:1.315*a,2:1.797*a})
        lens.level=2
        lens.pending=(2,1,50.,rt.world.sequence)
        cam['isBinocular']=False
        observe(rt,cam,1.24)
        self.assertIsNone(lens.pending)
        cam['isBinocular']=True
        observe(rt,cam,lens.fov[2],27.)
        self.assertEqual(lens.level,2)
        self.assertFalse(lens.disabled)
        self.assertTrue(any(e['kind']=='scope_step_interrupted' for e in rt.events))
        self.assertFalse(any(e['kind']=='scope_step_unchanged' for e in rt.events))
        io=Mock()
        lens.prepared=(rt.world.sequence,38455,None)
        lens.request=1
        self.assertTrue(lens.adjust(rt,io,NS(entity_id=38455),rt.world.game_clock,cam))
        io.scope_notch.assert_called_once_with(1,rt.world.sequence,38455,lens.fov[2])

    def test_late_short_callback_cannot_revert_a_confirmed_detent_or_rescale_the_servo(self):
        rt,cam,ref=fixture()
        a=ref['reference_fov']
        lens=rt.lens
        lens.pending=(0,1,50.,rt.world.sequence)
        lens.armed_at=50.
        observe(rt,cam,1.42*a)
        saved=rt._scope_response_signature
        lens.proof=(rt.world.sequence,lens.level)
        previous=deepcopy(rt.frame['components'])
        previous['global']['camera'][0]['data']['frustumAngle']=a
        rt._observe_camera_response(dict(components=previous,sequence=rt.world.sequence),rt.viewport_mapping)
        self.assertEqual(lens.level,1)
        self.assertEqual(lens.proof,(rt.world.sequence,1))
        self.assertEqual(rt._scope_response_signature,saved)
        self.assertEqual(rt.actor.cadence.reference_scale,saved[2])
        rt._observe_camera_response(dict(components=rt.frame['components'],sequence=rt.world.sequence),rt.viewport_mapping)
        self.assertEqual(rt._scope_response_signature,saved)

    def test_unknown_zoom_expires_to_a_hold_until_a_measured_lens_returns(self):
        rt,cam,ref=fixture()
        a=ref['reference_fov']
        lens=rt.lens;io=Mock()
        lens.pending=(0,1,50.,rt.world.sequence)
        observe(rt,cam,a*2.5,1.7)
        self.assertIsNone(lens.pending)
        self.assertIsNone(lens.level)
        self.assertTrue(lens.disabled)
        self.assertTrue(any(e['kind']=='scope_unverified_hold' for e in rt.events))
        self.assertTrue(lens.adjust(rt,io,NS(entity_id=11),51.7,cam))
        observe(rt,cam,a)
        self.assertEqual(lens.level,0)
        self.assertIsNone(lens.proof)
        self.assertFalse(lens.adjust(rt,io,NS(entity_id=11),52.1,cam))
        io.scope_notch.assert_not_called()

    def test_each_confirmation_needs_a_matching_live_target_and_both_cameras(self):
        rt,cam,ref=fixture(True)
        lens=rt.lens
        lens.subject=81
        data=dict(cam,isTactical=False,observing=False,isAnimating=False)
        reply=dict(game_clock=50.4,projection=dict(target_reference=dict(
                   target_ui_id=81,state='observed',camera=data)),own_weapon=dict(
                   state='observed',target_snapshot_complete=True,
                   components={'global':dict(camera=[dict(data=deepcopy(data))])}))
        self.assertTrue(lens.confirms(reply,81))
        self.assertFalse(lens.confirms(reply,82))
        self.assertFalse(lens.confirms(dict(reply,own_weapon=None),81))
        for key,val in (('isTactical',True),('observing',True),('frustumAngle',.39),('isAnimating',True)):
            changed=deepcopy(reply)
            changed['own_weapon']['components']['global']['camera'][0]['data'][key]=val
            self.assertFalse(lens.confirms(changed,81))
        reply['own_weapon']['target_snapshot_complete']=False
        self.assertFalse(lens.confirms(reply,81))

    def test_wheel_input_is_one_checked_change_not_a_mouse_press(self):
        clock=Clock();backend=FakeBackend()
        io=BoundedInput(backend,lambda:clock.now,clock.sleep)
        proof=Mock()
        io.scope_notch(-1,before_send=proof)
        proof.assert_called_once()
        self.assertEqual([r[0]for r in backend.events],['scope_notch'])
        for bad in (-3,0,3,False):
            with self.assertRaises(ValueError):io.scope_notch(bad,before_send=proof)
        self.assertEqual(len(backend.events),1)
