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


# Include the reported 2400x1350 / 120 DPI client, non-16:9 ratios,
# fractional logical axes and a window dragged across display scales.
SIZES=((640,480),(854,480),(800,600),(1024,768),(1280,720),(1280,800),(1280,960),
       (1320,880),(1365,767),(1366,768),(1400,1050),(1440,900),(1536,864),(1600,900),
       (1600,1000),(1680,1050),(1792,1120),(1920,1080),(1920,1083),(1920,1200),
       (2256,1504),(2304,1440),(2400,1350),(2560,1440),(2560,1600),(2880,1800),
       (3440,1440),(3840,2160),(5120,1440),(7680,2160),(7680,4320))
SCALES=(1,1.25,1.5,1.75,2)
DPIS=(96,120,144,168,192)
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
    def test_ceiled_stage_uses_verified_render_aspect_for_scope(self):
        ref=json.loads((ROOT/'output/scope-camera-response-reference.json').read_bytes())
        stage=dict(width=1536,height=867,scale=1.25,widthNotScaled=1920,heightNotScaled=1083)
        angle=.1380957507779712*1920/1083*9/16
        scope_pixels_per_count((1536,867),angle,ref,stage_metadata=stage)
        with self.assertRaisesRegex(ValueError,'magnification'):
            scope_pixels_per_count((1536,867),angle*1.01,ref,stage_metadata=stage)

    def test_render_aspect_with_rounded_stage_and_original_zoom_guard(self):
        ref=json.loads((ROOT/'output/scope-camera-response-reference.json').read_bytes())
        recovered=set()
        for width,height in SIZES:
            if width/height>1.8:
                continue
            angle=.1380957507779712*width/height*9/16
            for k in SCALES:
                with self.subTest(client=(width,height),scale=k):
                    size=round(width/k),round(height/k)
                    stage=dict(width=size[0],height=size[1],widthNotScaled=width,heightNotScaled=height,scale=k)
                    result=scope_pixels_per_count(size,angle,ref,stage_metadata=stage)
                    try:
                        previous=scope_pixels_per_count(size,angle,ref)
                    except ValueError:
                        recovered.add((width,height,k))
                        self.assertEqual(result,tuple(g*size[1]/1080 for g in ref['pixels_per_count']))
                    else:
                        self.assertEqual(result,previous)
                    with self.assertRaisesRegex(ValueError,'magnification'):
                        scope_pixels_per_count(size,angle*1.01,ref,stage_metadata=stage)
        # Count distinct render sizes, not repetitions of the 4:3 and
        # 16:10 samples that are now part of the shared matrix.
        self.assertEqual(len(recovered),39)
        self.assertIn((1920,1083,1.25),recovered)
        self.assertIn((1365,767,2),recovered)

    def test_rounded_aspect_needs_complete_consistent_metadata(self):
        stage=dict(width=853,height=640,widthNotScaled=1280,heightNotScaled=960,scale=1.5)
        ref=json.loads((ROOT/'output/scope-camera-response-reference.json').read_bytes())
        for bad in ({'scale':True},{'scale':1.51},{'width':852},{'heightNotScaled':None},
                    {'widthNotScaled':1280.01},{'heightNotScaled':959},{'scale':float('nan')}):
            with self.subTest(bad=bad),self.assertRaisesRegex(ValueError,'magnification'):
                scope_pixels_per_count((853,640),.10357181539848881,ref,stage_metadata=dict(stage,**bad))

    def test_reported_angles_after_live_window_changes(self):
        # Client 13699633. Unanimated HUD observations in a single session.
        # This checks the reported FOV encoding, not mouse sensitivity.
        observed=((1440,900,1.1170107054264946,.12428617662617825),
                  (1280,960,.9308422683927091,.10357181539848881),
                  (1600,900,1.2411229967823516,.1380957507779712))
        ref=json.loads((ROOT/'output/scope-camera-response-reference.json').read_bytes())
        wide=json.loads((ROOT/'output/wide-camera-response-calibration.json').read_bytes())
        native=wide_mouse_counts((120.,-80.),(1920,1080),1.2411229967823516,wide)
        for w,h,a,b in observed:
            with self.subTest(display=(w,h)):
                for value,expected in ((a,1.2411229967823516),(b,.1380957507779712)):
                    self.assertAlmostEqual(value*h/w*16/9/expected,1.,delta=1e-7)
                delta=wide_mouse_counts((120*h/1080,-80*h/1080),(w,h),a,wide)
                self.assertLess(math.dist(delta,native),.0001)
                gains=scope_pixels_per_count((w,h),b,ref)
                if w*9==h*16:
                    native_gain=scope_pixels_per_count((1920,1080),b,ref)
                else:
                    native_gain=ref['pixels_per_count']
                for g,baseline in zip(gains,native_gain):
                    self.assertAlmostEqual(g,baseline*h/1080,places=10)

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
                    # For odd axes the centre lies between two pixels.
                    self.assertEqual(ClientRect(0,0,w,h).client_point((sw/2,sh/2),(sw,sh)),(round(w/2),round(h/2)))
        self.assertEqual(tracker.generation,len(SIZES)*len(SCALES)*len(DPIS))
