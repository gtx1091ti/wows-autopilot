"""Cross-display UI tests. All trajectories and input receipts are in memory."""
from dataclasses import replace
from math import radians
import unittest

from tests import test_runtime_viewport as runtime
from tests import test_target_acquisition as acquisition
from tests import test_secondary_training_execution as secondary
from tests import test_training_torpedo_cycle as mode
from tests.test_viewport_matrix import SIZES, SCALES, DPIS
from wows_autopilot.cadenced_aim import CadencedAim
from wows_autopilot.training_torpedo_cycle import can_enter


def displays():
    for width,height in SIZES:
        for k in SCALES:
            yield dict(width=round(width/k),height=round(height/k),scale=k,
                       widthNotScaled=width,heightNotScaled=height)


class DisplayControls(unittest.TestCase):
    def test_first_centering_deadband_tracks_the_scope_lens(self):
        for d in displays():
            w,h=d['width'],d['height']
            for angle,scale in ((.138,w/1920),(.138*w*9/(h*16),h/1080)):
                for offset in (7.8,8.2):
                    with self.subTest(display=d,angle=angle,offset=offset):
                        case=acquisition.TargetAcquisitionTests()
                        case.setUp()
                        case.camera['frustumAngle']=angle
                        case.frame['components']['global']['stage'][0]['data']=d
                        x,y=w/2+offset*scale,h/2
                        case.target.screen_xy=(x,y)
                        case.acq.observe(case.world,case.frame,7,case.reply(x,y),None,case.io,100.,0.)
                        self.assertEqual(case.acq.route=='scope_body_capture',offset>8)

    def test_same_projected_angle_produces_same_integer_stroke(self):
        # A fixed horizontal FOV is one supported interpretation. Vary the
        # logical canvas and the physical pixel density independently.
        baseline=None
        for d in displays():
            with self.subTest(display=d):
                rt,frame,ref=runtime.RuntimeViewportTests().fixture(
                    client=(d['widthNotScaled'],d['heightNotScaled']))
                frame['components']['global']['stage'][0]['data']=d
                c=rt.actor.cadence=CadencedAim()
                rt._observe_viewport(frame)
                ratio=d['width']/ref['reference_stage_ui'][0]
                self.assertAlmostEqual(c.tolerance,4*ratio)
                trace=[]
                for i in range(3):
                    start=i*.9
                    target=(73.32,-26.45) if i!=1 else (-32.22,38.08)
                    c.observe('sample',i,tuple(v*ratio for v in target),start,start)
                    for j in range(100):
                        t=start+j/120
                        delta=c.step(t)
                        if delta:c.committed(delta,t)
                        trace.append(delta)
                self.assertTrue(any(trace))
                if baseline is None:baseline=trace
                self.assertEqual(trace,baseline)

    def test_marker_reaches_recording_backend_with_actual_permit(self):
        helper=secondary.SecondaryTrainingExecutionTests()
        for d in displays():
            w,h=d['widthNotScaled'],d['heightNotScaled']
            for dpi in DPIS:
                with self.subTest(display=d,dpi=dpi):
                    f=helper.fixture()
                    f.binding=f.backend.binding=replace(f.binding,width=w,height=h,dpi=dpi,
                                                        coordinate_space='physical_client_pixels')
                    f.frame['components']['global']['stage'][0]['data']=d
                    x,y=d['width']*.69,d['height']*.58
                    f.target.screen_xy=(x,y)
                    f.frame['components']['visible_entities']['21']['screenPosition']['position']=dict(x=x,y=y)
                    f.action['point']=[round(x*w/d['width']),round((y-25)*h/d['height'])]
                    helper.authorize(f)
                    receipt=f.io.click(f.action['point'],ctrl=True,duration=.12)
                    self.assertTrue(receipt['input_confirmed'])
                    self.assertEqual(f.backend.events[1],('move_absolute',*f.action['point']))

    def test_mode_ui_and_camera_packets_with_recorded_frame_and_mock_ack(self):
        mode.TrainingCycleTests.setUpClass()
        baseline=None
        for d in displays():
            with self.subTest(display=d):
                f=mode.TrainingCycleTests()
                f.setUp()
                f.ui['stage'][0]['data']=d
                f.entities[f.target]['screenPosition'].update(behindCamera=False,extended=False,
                    position=dict(x=d['width']*.5,y=d['height']*.45))
                self.assertTrue(can_enter(f.frame,f.plan,f.target))
                f.align()
                f.turn_view(-radians(6))
                self.assertEqual(f.step(),'adjust_view')
                f.tick(f.now,.3)
                trace=[call.args for call in f.io.aim_step.call_args_list]
                self.assertTrue(trace)
                if baseline is None:baseline=trace
                self.assertEqual(trace,baseline)
                f.turn_view(radians(6))
                self.assertEqual(f.step(1),'waiting_reload')
                f.guns[1]['data']['state']=3
                self.assertEqual(f.step(2),'waiting_reload')
                f.guns[3]['data']['state']=3
                self.assertEqual(f.step(3),'return')
                self.assertEqual(f.io.training_torpedo_click.call_count,2)
