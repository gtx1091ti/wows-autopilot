"""Read-only binding of the already selected foreground game window."""
import ctypes as C,json,os
from pathlib import Path,PureWindowsPath
import sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.windows_input import (DWORD,RECT,WindowBinding,Win32Backend,
    configure_thread_dpi_api,physical_client_coordinates)
from dataclasses import asdict
from wows_autopilot.runtime_paths import game_executable


def main():
    expected=PureWindowsPath(game_executable())
    user=C.WinDLL('user32',use_last_error=True);kernel=C.WinDLL('kernel32',use_last_error=True)
    user.GetForegroundWindow.restype=C.c_void_p
    user.GetWindowThreadProcessId.argtypes=[C.c_void_p,C.POINTER(DWORD)]
    user.GetClientRect.argtypes=[C.c_void_p,C.POINTER(RECT)]
    configure_thread_dpi_api(user)
    kernel.OpenProcess.argtypes=[DWORD,C.c_int,DWORD];kernel.OpenProcess.restype=C.c_void_p
    kernel.QueryFullProcessImageNameW.argtypes=[C.c_void_p,DWORD,C.c_wchar_p,C.POINTER(DWORD)]
    kernel.CloseHandle.argtypes=[C.c_void_p]
    hwnd=user.GetForegroundWindow();pid=DWORD();user.GetWindowThreadProcessId(hwnd,C.byref(pid))
    handle=kernel.OpenProcess(0x1000,False,pid.value)
    if not handle:raise RuntimeError('foreground process identity unavailable')
    try:
        size=DWORD(32768);buf=C.create_unicode_buffer(size.value)
        if not kernel.QueryFullProcessImageNameW(handle,0,buf,C.byref(size)):raise RuntimeError('foreground path unavailable')
        if PureWindowsPath(buf.value)!=expected:raise RuntimeError('foreground window is not the selected game client')
        with physical_client_coordinates(user):
            rect=RECT()
            if not user.GetClientRect(hwnd,C.byref(rect)):raise RuntimeError('game client rectangle unavailable')
            dpi=user.GetDpiForWindow(hwnd)
            if not dpi:raise RuntimeError('game window DPI unavailable')
            binding=WindowBinding(int(hwnd),pid.value,str(expected),rect.right,rect.bottom,
                dpi=dpi,coordinate_space='physical_client_pixels')
        Win32Backend(binding).assert_target()
        path=ROOT/'evidence/live-window.json';backup=ROOT/'output/window-binding-before-20261205-resume.json'
        if os.environ.get('WOWS_REPLAY_ONLY')!='1' and path.exists() and not backup.exists():backup.write_bytes(path.read_bytes())
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(asdict(binding),indent=2),encoding='utf-8')
        print(json.dumps({'binding':asdict(binding),'input_sent':False}))
    finally:kernel.CloseHandle(handle)


if __name__=='__main__':main()
