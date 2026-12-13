"""Cross-display checks with synthetic camera landmarks. No native input."""
import json
import math
from pathlib import Path
import unittest

from tests import test_projection_geometry as geometry
from wows_autopilot.camera_response import wide_mouse_counts, scope_pixels_per_count
from wows_autopilot.projection_geometry import calibrate_camera
from wows_autopilot.viewport_contract import ClientRect, ViewportRefresh, hud_marker_point
from wows_autopilot.windows_input import WindowBinding


SIZES=((640,480),(854,480),(800,600),(1024,768),(1280,720),(1280,800),(1366,768),
       (1600,900),(1920,1080),(1920,1200),(2560,1440),(2880,1800),(3440,1440),
       (3840,2160),(5120,1440),(7680,2160),(7680,4320))
SCALES=(1,1.25,1.5,1.75,2)
DPIS=(96,120,144,192)
ROOT=Path(__file__).resolve().parents[1]


def synthetic_pose(w,h,*,angle,vertical):
    # Reproject a single 3-D camera pose onto a fresh sensor. The same
    # physical landmarks are used regardless of the chosen window.
    true_horizontal=2*math.atan(math.tan(angle/2)*w/h) if vertical else angle
    packet,_,center=geometry.ProjectionGeometryTests().fixture(fov=true_horizontal)
    for point in packet['points']:
        p=point['screen']['position']
        p['x']=w/2+(p['x']-960)*w/1920
        p['y']=h/2+(p['y']-540)*w/1920
    reported=angle*w/h if vertical else angle
    pose=calibrate_camera(packet['points'],dict(width=w,height=h),reported,wide=vertical)
    return center,pose


class MatrixTests(unittest.TestCase):
    def test_marker_positions_preserve_original_rounding_including_edges(self):
        for width,height in SIZES:
            rect=ClientRect(0,0,width,height)
            for scale in SCALES:
                w,h=round(width/scale),round(height/scale)
                for x in (0,.5,w*.01,w*.25,w*.5,w*.93,w-.51,w-.01):
                    for y in (25,25.5,h*.5,h*.97,h-.01):
                        stage=dict(width=w,height=h)
                        expected=(round(x*width/w),round((y-25)*height/h))
                        if expected[0]>=width or expected[1]>=height:
                            with self.assertRaises(ValueError):hud_marker_point((x,y),stage,rect)
                        else:
                            self.assertEqual(hud_marker_point((x,y),stage,rect),expected)

    def test_pose_and_relative_motion_across_aspects(self):
        wide=json.loads((ROOT/'output/wide-camera-response-calibration.json').read_bytes())
        scope=json.loads((ROOT/'output/scope-camera-response-reference.json').read_bytes())
        reference_wide=None
        reference_scope=None
        for width,height in SIZES:
            for scale in SCALES:
                w,h=round(width/scale),round(height/scale)
                with self.subTest(size=(width,height),scale=scale):
                    v=math.radians(40)
                    center,pose=synthetic_pose(w,h,angle=v,vertical=True)
                    self.assertLess(math.dist(center,pose['center_native']),1e-5)
                    self.assertLess(pose['maximum_error_ui_pixels'],1e-5)
                    delta=wide_mouse_counts((.15*pose['focal'],.04*pose['focal']),(w,h),v*w/h,wide)
                    if reference_wide is None:reference_wide=delta
                    self.assertLess(math.dist(delta,reference_wide),1e-6)
                    # Measure all accepted interpretations independently.
                    ratio=w/h/(16/9)
                    fov=scope['reference_fov']
                    for angle in (fov,2*math.atan(math.tan(fov/2)*ratio),fov*ratio):
                        gain=scope_pixels_per_count((w,h),angle,scope)
                        center,pose=synthetic_pose(w,h,angle=angle,vertical=False)
                        self.assertLess(math.dist(center,pose['center_native']),1e-5)
                        self.assertLess(pose['maximum_error_ui_pixels'],1e-5)
                        counts=tuple(.005*pose['focal']/g for g in gain)
                        if reference_scope is None:reference_scope=counts
                        for actual,base in zip(counts,reference_scope):
                            self.assertLess(abs(actual/base-1),.01)

    def test_live_style_rebind_chain_at_rounded_dimensions(self):
        binding=WindowBinding(10,20,'WorldOfWarships64.exe',1920,1080,96,'physical_client_pixels')
        tracker=ViewportRefresh(binding,'fixture')
        seq=0
        for w,h in SIZES:
            for k in SCALES:
                for dpi in DPIS:
                    current=WindowBinding(10,20,binding.executable,w,h,dpi,binding.coordinate_space)
                    sw,sh=round(w/k),round(h/k)
                    stage=dict(width=sw,height=sh,scale=k,widthNotScaled=w,heightNotScaled=h)
                    for expected in ('hold','ready'):
                        seq+=1
                        frame=dict(session='demo',battle_serial=1,sequence=seq,game_clock=seq/2,
                            probe_sampling={'capture_limits':{'id':'fixture'}},
                            components={'global':{'stage':[{'data':stage}]}})
                        self.assertEqual(tracker.observe(frame,current,changed=True,age=.1),expected)
                    tracker.commit()
                    self.assertEqual(tracker.observe(frame,current,changed=False,age=.1),'current')
                    # Replay the same observation via the steady-state path.
                    self.assertEqual(tracker.observe(frame,current,changed=False,age=.1),'current')
                    self.assertEqual(ClientRect(0,0,w,h).client_point((sw/2,sh/2),(sw,sh)),(w//2,h//2))
        self.assertEqual(tracker.generation,len(SIZES)*len(SCALES)*len(DPIS))
