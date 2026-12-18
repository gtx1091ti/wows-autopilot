import copy
from dataclasses import asdict
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from wows_autopilot.viewport_contract import ClientRect, image_content_rect, validate_stage_client_mapping, hud_marker_point
from wows_autopilot.windows_input import (
    WindowBinding,Win32Backend,BoundedInput,physical_client_coordinates,absolute_coordinates)


class ViewportContractTests(unittest.TestCase):
    def test_coop_dock_ceil_125_scale_needs_both_physical_dimensions(self):
        frame=self.frame(1536,867,1.25)
        binding=self.binding(1920,1083)
        stage=frame['components']['global']['stage'][0]['data']
        stage.update(widthNotScaled=1920,heightNotScaled=1083)
        mapping=validate_stage_client_mapping(frame,binding)
        self.assertTrue(mapping['logical_size_rounded'])
        self.assertAlmostEqual(mapping['scale_y'],1083/867)
        self.assertEqual(mapping['scale_x'],1.25)
        for key,value in [('width',1537),('height',868),('height',865),('heightNotScaled',1084)]:
            bad=copy.deepcopy(frame)
            bad['components']['global']['stage'][0]['data'][key]=value
            with self.assertRaises(ValueError):
                validate_stage_client_mapping(bad,binding)
        del stage['widthNotScaled']
        with self.assertRaises(ValueError):
            validate_stage_client_mapping(frame,binding)

    def test_marker_does_not_clamp_rounded_outside_coordinate(self):
        rect=ClientRect(11,22,1920,1080)
        stage=dict(width=1920,height=1080)
        self.assertEqual(hud_marker_point((1919.49,505),stage,rect),(1930,502))
        with self.assertRaises(ValueError):hud_marker_point((1919.51,505),stage,rect)

    def test_nearest_integer_stage_must_have_both_unscaled_dimensions(self):
        frame=self.frame(1093,614,1.25)
        binding=self.binding(1366,768)
        stage=frame['components']['global']['stage'][0]['data']
        stage.update(widthNotScaled=1366,heightNotScaled=768)
        mapping=validate_stage_client_mapping(frame,binding)
        self.assertTrue(mapping['logical_size_rounded'])
        self.assertAlmostEqual(mapping['scale_x'],1366/1093)
        self.assertAlmostEqual(mapping['scale_y'],768/614)
        for width in (1092,1093.1):
            stage.update(width=width)
            with self.assertRaises(ValueError):validate_stage_client_mapping(frame,binding)
        stage.update(width=1093)
        del stage['heightNotScaled']
        with self.assertRaises(ValueError):validate_stage_client_mapping(frame,binding)

    def test_explicit_hud_rect_does_not_establish_3d_view(self):
        frame=self.frame(1920,1080,1.5)
        binding=self.binding(2880,1800)
        with self.assertRaises(ValueError):validate_stage_client_mapping(frame,binding)
        rect=ClientRect(0,90,2880,1620)
        mapped=validate_stage_client_mapping(frame,binding,hud_rect=rect)
        self.assertEqual(mapped['hud_rect_px'],(0,90,2880,1710))
        self.assertFalse(mapped['render_rect_verified'])
        self.assertEqual(rect.client_point((960,540),(1920,1080)),(1440,900))
        with self.assertRaises(ValueError):rect.logical_point((20,30),(1920,1080))
        with self.assertRaises(ValueError):
            validate_stage_client_mapping(frame,binding,hud_rect=ClientRect(0,200,2880,1620))

    def test_paired_bands_including_4_3_and_32_9(self):
        from PIL import Image
        for size,box in [((640,480),(0,60,640,420)),((2880,1800),(0,90,2880,1710)),
                         ((3440,1440),(440,0,3000,1440)),((5120,1440),(1280,0,3840,1440))]:
            image=Image.new('RGB',size)
            image.paste('gray',box)
            rect=image_content_rect(image)
            self.assertEqual(rect.box,box)
            for u,v in [(0,0),(.5,.5),(.15,.8),(.99,.99)]:
                pt=(u*1920,v*1080)
                result=rect.logical_point(rect.client_point(pt,(1920,1080)),(1920,1080))
                self.assertAlmostEqual(pt[0],result[0],delta=960/rect.width+.00001)
                self.assertAlmostEqual(pt[1],result[1],delta=540/rect.height+.00001)
            image.paste('white',(0,0,20,20))
            self.assertEqual(image_content_rect(image).box,(0,0,*size))

    def frame(self,width=1920,height=1080,scale=1):
        return {'session':'s','battle_serial':1,'sequence':10,'components':{'global':{'stage':[
            {'entity_id':9,'data':{'width':width,'height':height,'scale':scale,
                                 'widthNotScaled':width*scale,'heightNotScaled':height*scale}}]}}}

    def binding(self,width=1920,height=1080,dpi=144):
        return WindowBinding(123,456,'D:/Games/WorldOfWarships64.exe',width,height,
            dpi=dpi,coordinate_space='physical_client_pixels')

    def test_windowed_client_and_game_ui_scale_are_independent_of_windows_dpi(self):
        for width,height,scale,dpi in ((1920,1080,1,144),(3840,2160,2,144),(1600,900,1,96),(2560,1440,1.5,192)):
            with self.subTest(width=width,scale=scale,dpi=dpi):
                result=validate_stage_client_mapping(self.frame(width/scale,height/scale,scale),self.binding(width,height,dpi))
                self.assertEqual(result['ui_to_client_scale'],scale)
                self.assertTrue(result['physical_binding_verified']);self.assertFalse(result['camera_gain_verified'])
                self.assertEqual(result['client_width_px'],width)

    def test_legacy_binding_parses_but_requires_explicit_nonformal_opt_out(self):
        old=WindowBinding(123,456,'D:/Games/WorldOfWarships64.exe',1920,1080)
        self.assertIsNone(old.dpi)
        with self.assertRaisesRegex(ValueError,'physical client'):validate_stage_client_mapping(self.frame(),old)
        self.assertFalse(validate_stage_client_mapping(self.frame(),old,require_physical=False)['physical_binding_verified'])
        self.assertEqual(WindowBinding(**asdict(self.binding())),self.binding())

    def test_partial_or_invalid_physical_binding_is_rejected(self):
        for dpi,space in ((None,'physical_client_pixels'),(144,None),(0,'physical_client_pixels'),
                          (True,'physical_client_pixels'),(144,'logical_client_pixels')):
            with self.subTest(dpi=dpi,space=space),self.assertRaises(ValueError):
                WindowBinding(123,456,'D:/Games/WorldOfWarships64.exe',1920,1080,dpi=dpi,coordinate_space=space)

    def test_unique_stage_both_axes_scale_and_unscaled_values_are_checked(self):
        for change in ('absent','duplicate','width','height','scale','unscaled','nan','bool'):
            frame=self.frame();rows=frame['components']['global']['stage'];stage=rows[0]['data']
            if change=='absent':rows.clear()
            elif change=='duplicate':rows.append(copy.deepcopy(rows[0]))
            elif change=='width':stage['width']=1600
            elif change=='height':stage['height']=1000
            elif change=='scale':stage['scale']=2
            elif change=='unscaled':stage['heightNotScaled']=2160
            elif change=='nan':stage['scale']=float('nan')
            else:stage['scale']=True
            with self.subTest(change=change),self.assertRaises(ValueError):
                validate_stage_client_mapping(frame,self.binding())


class PhysicalWindowCoordinateTests(unittest.TestCase):
    def backend(self):
        state=NS(context=1,dpi=144,size=(1920,1080),origin=(100,200),focus=123,events=[],contexts=[])
        backend=Win32Backend.__new__(Win32Backend)
        backend.binding=WindowBinding(123,456,'D:/Games/WorldOfWarships64.exe',1920,1080,
            dpi=144,coordinate_space='physical_client_pixels')
        backend.stop_on_escape=True
        def context(value):
            previous=state.context;state.context=value;state.contexts.append(value);return previous
        def rectangle(hwnd,pointer):
            self.assertEqual(state.context,-4)
            pointer._obj.right,pointer._obj.bottom=state.size;return 1
        def dpi(hwnd):self.assertEqual(state.context,-4);return state.dpi
        def pid(hwnd,pointer):pointer._obj.value=456;return 1
        def executable(handle,flags,buffer,length):buffer.value=backend.binding.executable;return 1
        def client_to_screen(hwnd,pointer):
            self.assertEqual(state.context,-4)
            pointer._obj.x+=state.origin[0];pointer._obj.y+=state.origin[1];return 1
        desktop={76:-1920,77:0,78:5760,79:2160}
        def metric(index):self.assertEqual(state.context,-4);return desktop[index]
        def send(count,pointer,size):
            state.events.append((pointer._obj.mi.dx,pointer._obj.mi.dy,pointer._obj.mi.dwFlags));return 1
        backend.user=NS(SetThreadDpiAwarenessContext=context,GetDpiForWindow=dpi,
            GetClientRect=rectangle,GetWindowThreadProcessId=pid,
            IsWindow=lambda hwnd:True,IsWindowVisible=lambda hwnd:True,IsIconic=lambda hwnd:False,
            GetForegroundWindow=lambda:state.focus,GetAsyncKeyState=lambda key:0,
            ClientToScreen=client_to_screen,GetSystemMetrics=metric,SendInput=send)
        backend.kernel=NS(OpenProcess=lambda *args:1,QueryFullProcessImageNameW=executable,CloseHandle=lambda handle:1)
        return backend,state

    def test_menu_cursor_checks_physical_origin_and_occlusion(self):
        backend,state=self.backend()
        state.origin=(-1600,144)
        def cursor(pointer):
            self.assertEqual(state.context,-4)
            pointer._obj.x=-1000
            pointer._obj.y=444
            return 1
        backend.user.GetCursorPos=cursor
        backend.user.WindowFromPoint=lambda pt:444
        backend.user.GetAncestor=lambda hwnd,kind:123
        self.assertTrue(backend.menu_cursor_matches((600,300)))
        self.assertTrue(backend.menu_cursor_matches((601,299)))
        self.assertFalse(backend.menu_cursor_matches((602,300)))
        backend.user.GetAncestor=lambda hwnd,kind:987
        with self.assertRaisesRegex(RuntimeError,'covered'):backend.menu_cursor_matches((600,300))
        self.assertEqual(state.context,1)
        self.assertEqual(state.events,[])

    def test_translation_is_resolved_each_time_in_physical_coordinates_and_context_restored(self):
        backend,state=self.backend();backend.assert_target()
        backend.send('move_absolute',600,300)
        self.assertEqual(state.events[-1][:2],absolute_coordinates(700,500,(-1920,0,5760,2160)))
        self.assertEqual(state.context,1)
        state.origin=(-1200,100);backend.assert_target();backend.send('move_absolute',600,300)
        self.assertEqual(state.events[-1][:2],absolute_coordinates(-600,400,(-1920,0,5760,2160)))
        self.assertEqual(state.events[-1][2],0x1|0x8000|0x4000)
        self.assertEqual(state.context,1)

    def test_size_or_dpi_change_hard_stops_and_does_not_auto_resume(self):
        for change in ('size','dpi'):
            backend,state=self.backend();raw=BoundedInput(backend);raw.check()
            if change=='size':state.size=(1600,900)
            else:state.dpi=192
            with self.subTest(change=change),self.assertRaisesRegex(RuntimeError,'changed'):raw.check()
            self.assertTrue(raw.cancel.is_set());self.assertEqual(state.context,1);self.assertEqual(state.events,[])
            state.size=(1920,1080);state.dpi=144
            with self.assertRaisesRegex(RuntimeError,'input stopped'):raw.check()

    def test_menu_rechecks_size_and_dpi_with_the_same_handle(self):
        backend,state=self.backend()
        self.assertIs(backend.after_client_reload(),backend)
        state.size=(1600,900)
        state.dpi=120
        with patch('wows_autopilot.windows_input.Win32Backend',autospec=True) as factory:
            updated=backend.after_client_reload()
            binding=factory.call_args.args[0]
            self.assertEqual((binding.hwnd,binding.pid),(123,456))
            self.assertEqual((binding.width,binding.height,binding.dpi),(1600,900,120))
            self.assertTrue(factory.call_args.kwargs['stop_on_escape'])
            updated.assert_target.assert_called_once()
        self.assertEqual(backend.binding.width,1920)
        self.assertEqual(state.context,1)
        self.assertFalse(state.events)

    def test_visible_nonforeground_game_cannot_follow_a_foreign_window(self):
        backend,state=self.backend()
        state.focus=999
        with patch('wows_autopilot.windows_input.Win32Backend') as factory:
            with self.assertRaisesRegex(RuntimeError,'lost focus'):
                backend.after_client_reload()
            factory.assert_not_called()
        self.assertEqual(state.focus,999)
        self.assertFalse(state.events)

    def test_focus_guard_waits_without_input_and_restores_thread_context(self):
        backend,state=self.backend();state.focus=999;raw=BoundedInput(backend)
        with self.assertRaisesRegex(RuntimeError,'lost focus'):raw.check()
        self.assertFalse(raw.cancel.is_set());self.assertEqual(state.context,1)
        self.assertEqual(state.events,[])
        state.focus=backend.binding.hwnd
        raw.check()
        self.assertEqual(state.context,1)

    def test_failed_context_switch_does_not_run_body_or_send_input(self):
        backend,state=self.backend();backend.user.SetThreadDpiAwarenessContext=lambda value:0
        with self.assertRaisesRegex(RuntimeError,'DPI context unavailable'):
            with physical_client_coordinates(backend.user):self.fail('unverified coordinate body ran')
        self.assertEqual(state.events,[])

    def test_body_failure_restores_original_thread_context(self):
        backend,state=self.backend()
        with self.assertRaisesRegex(ValueError,'fixture'):
            with physical_client_coordinates(backend.user):raise ValueError('fixture')
        self.assertEqual(state.context,1);self.assertEqual(state.contexts,[-4,1])


if __name__=='__main__':unittest.main()
