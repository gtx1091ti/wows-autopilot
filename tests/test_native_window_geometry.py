"""Win32 smoke test with a private invisible window and synthetic HUD data."""
import ctypes as C
from ctypes import wintypes as W
import os
import sys
import unittest

from tests.test_viewport_matrix import SIZES, SCALES
from wows_autopilot.viewport_contract import ViewportRefresh
from wows_autopilot.windows_input import (
    RECT, POINT, WindowBinding, configure_thread_dpi_api, physical_client_coordinates,
    physical_client_metrics)


@unittest.skipUnless(os.name=='nt','Windows geometry')
class NativeWindowTests(unittest.TestCase):
    def test_nonactivating_client_rect_changes(self):
        api=C.WinDLL('user32',use_last_error=True)
        configure_thread_dpi_api(api)
        api.GetThreadDpiAwarenessContext.restype=C.c_void_p
        api.CreateWindowExW.argtypes=[W.DWORD,W.LPCWSTR,W.LPCWSTR,W.DWORD,C.c_int,C.c_int,
            C.c_int,C.c_int,W.HWND,W.HMENU,W.HINSTANCE,C.c_void_p]
        api.CreateWindowExW.restype=W.HWND
        api.DestroyWindow.argtypes=[W.HWND]
        api.IsWindowVisible.argtypes=[W.HWND]
        api.GetClientRect.argtypes=[W.HWND,C.POINTER(RECT)]
        api.ClientToScreen.argtypes=[W.HWND,C.POINTER(POINT)]
        api.ScreenToClient.argtypes=[W.HWND,C.POINTER(POINT)]
        api.GetForegroundWindow.restype=W.HWND
        api.SetWindowPos.argtypes=[W.HWND,W.HWND,C.c_int,C.c_int,C.c_int,C.c_int,W.UINT]
        initial=api.GetThreadDpiAwarenessContext()
        with physical_client_coordinates(api):
            # Disabled popup, WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW, never shown.
            hwnd=api.CreateWindowExW(0x08000080,'STATIC','',0x88000000,0,0,640,480,
                                     None,None,None,None)
            if not hwnd:raise C.WinError(C.get_last_error())
            try:
                base=WindowBinding(hwnd,os.getpid(),sys.executable,*physical_client_metrics(api,hwnd),
                                   'physical_client_pixels')
                tracker=ViewportRefresh(base,'native-window')
                seq=0
                for i,(w,h) in enumerate(SIZES):
                    x,y=((-200,40) if i%2 else (10,20))
                    # No activation, no z-order change, no paint.
                    if not api.SetWindowPos(hwnd,None,x,y,w,h,0x001C):
                        raise C.WinError(C.get_last_error())
                    self.assertFalse(api.IsWindowVisible(hwnd))
                    self.assertNotEqual(api.GetForegroundWindow(),hwnd)
                    measured=physical_client_metrics(api,hwnd)
                    self.assertEqual(measured[:2],(w,h))
                    self.assertGreater(measured[2],0)
                    live=WindowBinding(hwnd,os.getpid(),sys.executable,*measured,'physical_client_pixels')
                    pt=POINT(w//2,h//2)
                    self.assertTrue(api.ClientToScreen(hwnd,C.byref(pt)))
                    self.assertEqual((pt.x,pt.y),(w//2+x,h//2+y))
                    self.assertTrue(api.ScreenToClient(hwnd,C.byref(pt)))
                    self.assertEqual((pt.x,pt.y),(w//2,h//2))
                    for scale in SCALES:
                        stage=dict(width=round(w/scale),height=round(h/scale),scale=scale,
                                   widthNotScaled=w,heightNotScaled=h)
                        for want in ('hold','ready'):
                            seq+=1
                            frame=dict(session='test',battle_serial=1,sequence=seq,game_clock=seq/2,
                                probe_sampling={'capture_limits':{'id':'native-window'}},
                                components={'global':{'stage':[{'data':stage}]}})
                            self.assertEqual(tracker.observe(frame,live,changed=True,age=.1),want)
                        tracker.commit()
                self.assertEqual(tracker.generation,len(SIZES)*len(SCALES))
            finally:
                self.assertTrue(api.DestroyWindow(hwnd))
        self.assertEqual(api.GetThreadDpiAwarenessContext(),initial)
