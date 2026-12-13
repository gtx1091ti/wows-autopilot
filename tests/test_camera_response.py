import unittest
import copy
import hashlib
import json
from pathlib import Path
from math import tan
from wows_autopilot.camera_response import wide_mouse_counts,scope_pixels_per_count

class CameraResponseTests(unittest.TestCase):
    def test_wide_angle_plan_handles_large_offsets_without_binocular_gain(self):
        c={'mode':'wide','axes':{'x':{'radians_per_count':.00115},'y':{'radians_per_count':.00119}}}
        focal=960/tan(1.24/2)
        result=wide_mouse_counts((focal*tan(.7),focal*tan(-.1)),(1920,1080),1.24,c)
        self.assertAlmostEqual(result[0],.7/.00115)
        self.assertAlmostEqual(result[1],-.1/.00119)
        with self.assertRaises(ValueError):wide_mouse_counts((10,10),(1920,1080),1.24,dict(c,mode='binocular'))


class ScopeCameraResponseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root=Path(__file__).resolve().parents[1]
        cls.reference=json.loads((cls.root/'output/scope-camera-response-reference.json').read_text(encoding='utf8'))

    def test_reference_binds_original_log_calibration_and_same_frame_stage_fov(self):
        ref=self.reference
        for key in ('calibration','original_input_log','original_frames'):
            self.assertEqual(hashlib.sha256((self.root/ref[key]['path']).read_bytes()).hexdigest(),ref[key]['sha256'])
        self.assertEqual(ref['reference_stage_ui'],[1920.,1080.])
        for row in ref['original_frames']['same_frame_evidence']:
            self.assertEqual([row['stage'][k] for k in ('width','height')],ref['reference_stage_ui'])
            self.assertEqual(row['camera']['frustumAngle'],ref['reference_fov'])
            self.assertTrue(row['camera']['isBinocular']);self.assertFalse(row['camera']['isAnimating'])
        self.assertFalse(ref['new_window_viewport_live_verified'])

    def test_original_stage_preserves_exact_two_axis_gain(self):
        ref=self.reference
        self.assertEqual(scope_pixels_per_count((1920,1080),ref['reference_fov'],ref),tuple(ref['pixels_per_count']))

    def test_new_ui_stage_scales_both_axes_by_the_same_focal_ratio(self):
        ref=self.reference
        result=scope_pixels_per_count((1280,720),ref['reference_fov'],ref)
        for actual,original in zip(result,ref['pixels_per_count']):self.assertAlmostEqual(actual,original*2/3)

    def test_height_only_change_does_not_independently_scale_vertical_gain(self):
        ref=self.reference
        self.assertEqual(scope_pixels_per_count((1920,1200),ref['reference_fov'],ref),tuple(ref['pixels_per_count']))

    def test_same_ui_stage_is_unchanged_by_physical_resolution_metadata(self):
        ref=copy.deepcopy(self.reference)
        ref['reference_client_evidence'].update(widthNotScaled=1920,heightNotScaled=1080,stage_scale=1)
        self.assertEqual(scope_pixels_per_count((1920,1080),ref['reference_fov'],ref),
                         scope_pixels_per_count((1920,1080),self.reference['reference_fov'],self.reference))

    def test_other_zoom_cannot_borrow_old_native_sensitivity(self):
        for fov in (.1,.14,1.2411384764057374):
            with self.subTest(fov=fov),self.assertRaisesRegex(ValueError,'magnification'):
                scope_pixels_per_count((1920,1080),fov,self.reference)

    def test_numeric_noise_is_not_treated_as_a_different_zoom(self):
        ref=self.reference
        actual=scope_pixels_per_count((1920,1080),ref['reference_fov']*(1+1e-8),ref)
        for a,b in zip(actual,ref['pixels_per_count']):self.assertAlmostEqual(a,b,places=7)

    def test_missing_or_invalid_ui_reference_fails_without_default_resolution(self):
        for stage in ((0,1080),(1920,float('nan')),(True,1080),(1920,),None):
            with self.subTest(stage=stage),self.assertRaises(ValueError):scope_pixels_per_count(stage,self.reference['reference_fov'],self.reference)
        for key,value in (('reference_stage_ui',[0,1080]),('pixels_per_count',[1,0]),('mode','wide'),('reference_fov',float('inf'))):
            ref=dict(self.reference,**{key:value})
            with self.subTest(key=key),self.assertRaises(ValueError):scope_pixels_per_count((1920,1080),self.reference['reference_fov'],ref)
