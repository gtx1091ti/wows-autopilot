"""Windowed input preconditions and logical-pixel scope response, no OS calls."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from wows_autopilot.combat_runtime import CombatRuntime
from wows_autopilot.windows_input import WindowBinding

ROOT=Path(__file__).resolve().parents[1]

class RuntimeViewportTests(unittest.TestCase):
    def fixture(self,client=(1920,1080),stage=(1920,1080,1)):
        reference=json.loads((ROOT/'output/scope-camera-response-reference.json').read_text())
        runtime=CombatRuntime.__new__(CombatRuntime)
        runtime.controller=NS(binding=WindowBinding(1,2,'WorldOfWarships64.exe',*client,144,'physical_client_pixels'))
        runtime.actor=NS(scope_camera_reference=reference,cadence=NS(trajectory=NS(scale=None)))
        runtime._viewport_signature=runtime._scope_response_signature=None
        runtime.viewport_mapping=None;runtime.events=[]
        frame={'sequence':1,'components':{'global':{'stage':[{'data':dict(width=stage[0],height=stage[1],scale=stage[2])}],
            'camera':[{'data':dict(isBinocular=True,isAnimating=False,frustumAngle=reference['reference_fov'])}]}}}
        return runtime,frame,reference

    def test_1080_client_keeps_old_gain_when_logical_stage_is_unchanged(self):
        runtime,frame,reference=self.fixture()
        runtime._observe_viewport(frame)
        self.assertEqual(runtime.actor.cadence.trajectory.scale,tuple(reference['pixels_per_count']))
        self.assertEqual(runtime.events[0]['client_width_px'],1920)
        self.assertFalse(runtime.events[1]['new_window_response_live_verified'])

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
