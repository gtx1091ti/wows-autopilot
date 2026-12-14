"""Windowed input preconditions and logical-pixel scope response, no OS calls."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch
from wows_autopilot.combat_runtime import CombatRuntime
from wows_autopilot.viewport_evidence import ViewportEvidence
from wows_autopilot.windows_input import WindowBinding

ROOT=Path(__file__).resolve().parents[1]

class RuntimeViewportTests(unittest.TestCase):
    def test_near_native_aspect_cannot_hide_a_different_zoom(self):
        for w,h,k in ((2253,1280,1.2),(3177,1805,1.5),(2561,1455,1.5),(1600,909,1)):
            with self.subTest(client=(w,h),scale=k):
                runtime,frame,ref=self.fixture((w,h),(round(w/k),round(h/k),k))
                g=frame['components']['global']
                g['stage'][0]['data'].update(widthNotScaled=w,heightNotScaled=h)
                cam=g['camera'][0]['data']
                actual=.1380957507779712*w/h*9/16
                cam.update(isBinocular=False,frustumAngle=1.2411229967823516*w/h*9/16)
                runtime._observe_viewport(frame)
                cam.update(isBinocular=True,frustumAngle=actual*1.01)
                with self.assertRaisesRegex(ValueError,'magnification'):
                    runtime._observe_viewport(frame)
                self.assertIsNone(runtime._scope_response_signature)
                cam['frustumAngle']=actual
                runtime._observe_viewport(frame)
                self.assertIsNotNone(runtime._scope_response_signature)

    def test_first_binocular_observation_in_short_callback_uses_full_stage(self):
        runtime,frame,ref=self.fixture((1280,960),(853,640,1.5))
        short=copy.deepcopy(frame['components'])
        short['global']['camera'][0]['data']['frustumAngle']=.10357181539848881
        full=frame['components']['global']
        full['stage'][0]['data'].update(widthNotScaled=1280,heightNotScaled=960)
        full['camera'][0]['data']['isAnimating']=True
        runtime.frame=frame
        runtime.require_viewport_binding=True
        runtime.map_calibrator=None
        runtime._observe_viewport(frame)
        self.assertIsNone(runtime._scope_response_signature)
        reply={'source_frame':1,'own_weapon':{'components':short}}
        runtime.exchange=NS(pending={'request':{}},accept=Mock(return_value=reply))
        self.assertIs(runtime._accept_projection({},1),reply)
        self.assertEqual(runtime.actor.cadence.trajectory.scale,tuple(g*640/1080 for g in ref['pixels_per_count']))

    def test_rounded_scope_uses_verified_stage_and_keeps_cache(self):
        runtime,frame,ref=self.fixture((1280,960),(853,640,1.5))
        stage=frame['components']['global']['stage'][0]['data']
        stage.update(widthNotScaled=1280,heightNotScaled=960)
        frame['components']['global']['camera'][0]['data']['frustumAngle']=.10357181539848881
        runtime._observe_viewport(frame)
        self.assertEqual(runtime.actor.cadence.trajectory.scale,tuple(g*640/1080 for g in ref['pixels_per_count']))
        frame['sequence']+=1
        with patch('wows_autopilot.combat_runtime.scope_pixels_per_count',side_effect=AssertionError):
            runtime._observe_viewport(frame)
        stage['widthNotScaled']=1279
        with self.assertRaisesRegex(ValueError,'unscaled'):
            runtime._observe_viewport(frame)

    def fixture(self,client=(1920,1080),stage=(1920,1080,1)):
        reference=json.loads((ROOT/'output/scope-camera-response-reference.json').read_text())
        runtime=CombatRuntime.__new__(CombatRuntime)
        runtime.controller=NS(binding=WindowBinding(1,2,'WorldOfWarships64.exe',*client,144,'physical_client_pixels'))
        runtime.actor=NS(scope_camera_reference=reference,cadence=NS(trajectory=NS(scale=None)))
        runtime._viewport_signature=runtime._scope_response_signature=None
        runtime.viewport_mapping=None;runtime.events=[]
        runtime.viewport_evidence=ViewportEvidence()
        frame={'sequence':1,'components':{'global':{'stage':[{'data':dict(width=stage[0],height=stage[1],scale=stage[2])}],
            'camera':[{'data':dict(isBinocular=True,isAnimating=False,frustumAngle=reference['reference_fov'])}]}}}
        return runtime,frame,reference

    def test_1080_client_keeps_old_gain_when_logical_stage_is_unchanged(self):
        runtime,frame,reference=self.fixture()
        runtime._observe_viewport(frame)
        self.assertEqual(runtime.actor.cadence.trajectory.scale,tuple(reference['pixels_per_count']))
        self.assertEqual(runtime.events[0]['client_width_px'],1920)
        self.assertFalse(runtime.events[1]['new_window_response_live_verified'])

    def test_native_stable_viewport_never_refits_or_recalibrates(self):
        runtime,frame,reference=self.fixture()
        runtime.frame=frame
        runtime.require_viewport_binding=True
        runtime.map_calibrator=None
        runtime._observe_viewport(frame)
        old=runtime.viewport_mapping
        reply={'own_weapon':{'components':frame['components']}}
        runtime.exchange=NS(pending=True,accept=Mock(return_value=reply))
        with patch('wows_autopilot.combat_runtime.validate_stage_client_mapping',side_effect=AssertionError), \
                patch('wows_autopilot.combat_runtime.scope_pixels_per_count',side_effect=AssertionError), \
                patch.object(runtime.viewport_evidence,'observe',side_effect=AssertionError):
            for n in range(2,20):
                frame['sequence']=n
                self.assertIsNone(runtime._accept_projection({},0))
                runtime._observe_viewport(frame)
                self.assertIs(runtime._accept_projection({},0),reply)
                self.assertEqual(runtime.viewport_mapping['source_frame'],n)
        self.assertEqual(old['source_frame'],1)
        reference['pixels_per_count'][0]*=2
        with self.assertRaisesRegex(ValueError,'response geometry'):runtime._observe_viewport(frame)

    def test_same_frame_cannot_hide_stage_change(self):
        runtime,frame,_=self.fixture()
        runtime._observe_viewport(frame)
        stage=frame['components']['global']['stage'][0]['data']
        for change in ({'scale':True},{'heightNotScaled':999},{'width':float('nan')}):
            with patch.dict(stage,change),self.assertRaises(ValueError):runtime._observe_viewport(frame)

    def test_short_projection_uses_same_verified_rounded_stage(self):
        runtime,frame,_=self.fixture(client=(1366,768),stage=(1093,614,1.25))
        callback=copy.deepcopy(frame['components'])
        full=frame['components']['global']['stage'][0]['data']
        full.update(widthNotScaled=1366,heightNotScaled=768)
        runtime.frame=frame
        runtime.require_viewport_binding=True
        runtime.map_calibrator=None
        runtime._observe_viewport(frame)
        mapping=runtime.viewport_mapping
        self.assertTrue(mapping['logical_size_rounded'])
        with patch.dict(full,{},clear=True):
            full.update(width=1093,height=614,scale=1.25)
            with self.assertRaises(ValueError):runtime._observe_viewport(frame)
        short=callback['global']['stage'][0]['data']
        reply={'source_frame':1,'own_weapon':{'components':callback},
               'projection':{'target_reference':{'state':'observed','stage':dict(short)}}}
        runtime.exchange=NS(pending={'request':{}},accept=Mock(return_value=reply))
        self.assertIs(runtime._accept_projection({},1),reply)
        self.assertIs(runtime.viewport_mapping,mapping)
        for key in ('width','height','scale','widthNotScaled','heightNotScaled'):
            with self.subTest(key=key):
                with patch.dict(short,{key:999}):
                    self.assertIsNone(runtime._accept_projection({},2))
                    self.assertEqual(runtime.events[-1]['part'],'callback')
        reply['projection']['target_reference']['stage']['height']=600
        self.assertIsNone(runtime._accept_projection({},3))
        self.assertEqual(runtime.events[-1]['part'],'reference')
        self.assertIs(runtime.viewport_mapping,mapping)

    def test_only_logical_width_changes_gain_and_changed_active_mapping_is_rejected(self):
        runtime,frame,reference=self.fixture(stage=(1280,720,1.5))
        runtime._observe_viewport(frame)
        for actual,original in zip(runtime.actor.cadence.trajectory.scale,reference['pixels_per_count']):
            self.assertAlmostEqual(actual,original*2/3)
        changed=copy.deepcopy(frame)
        changed['components']['global']['stage'][0]['data'].update(width=1920,height=1080,scale=1)
        with self.assertRaisesRegex(ValueError,'viewport changed'):runtime._observe_viewport(changed)

    def test_small_fov_float_noise_keeps_stroke_scale_but_new_zoom_is_rejected(self):
        runtime,frame,_=self.fixture();runtime._observe_viewport(frame)
        original=runtime.actor.cadence.trajectory.scale
        camera=frame['components']['global']['camera'][0]['data'];camera['frustumAngle']*=1+1e-8
        runtime._observe_viewport(frame)
        self.assertEqual(runtime.actor.cadence.trajectory.scale,original)
        camera['frustumAngle']*=2
        with self.assertRaisesRegex(ValueError,'FOV differs'):runtime._observe_viewport(frame)

    def test_bad_stage_never_reaches_scope_response(self):
        runtime,frame,_=self.fixture(stage=(1280,720,1))
        with self.assertRaisesRegex(ValueError,'physical client dimensions'):runtime._observe_viewport(frame)
        self.assertIsNone(runtime.actor.cadence.trajectory.scale)

    def test_recorded_windowed_scope_rounding_is_accepted_but_new_zoom_still_is_not(self):
        runtime,frame,reference=self.fixture(stage=(1536,864,1.25))
        camera=frame['components']['global']['camera'][0]['data']
        camera['frustumAngle']=0.1380957507779712
        runtime._observe_viewport(frame)
        for value,old in zip(runtime.actor.cadence.trajectory.scale,reference['pixels_per_count']):
            self.assertAlmostEqual(value,old*.8,delta=old*.00002)
        camera['frustumAngle']=reference['reference_fov']*1.001
        with self.assertRaisesRegex(ValueError,'FOV differs'):runtime._observe_viewport(frame)

if __name__=='__main__':unittest.main()
