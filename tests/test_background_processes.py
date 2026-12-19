"""Check Windows service ownership without interacting with a desktop or game."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch


@unittest.skipUnless(os.name=='nt','Windows background service')
class BackgroundProcessTests(unittest.TestCase):
    def test_consoleless_child_reports_ownership_without_creating_a_window(self):
        script = """
import ctypes as C, json, os
from ctypes import wintypes as W
user=C.WinDLL('user32')
kernel=C.WinDLL('kernel32')
kernel.GetConsoleWindow.restype=W.HWND
user.GetForegroundWindow.restype=W.HWND
user.GetWindowThreadProcessId.argtypes=[W.HWND,C.POINTER(W.DWORD)]
pid=W.DWORD()
hwnd=user.GetForegroundWindow()
if hwnd:
    user.GetWindowThreadProcessId(hwnd,C.byref(pid))
print(json.dumps(dict(console=bool(kernel.GetConsoleWindow()),foreground=pid.value==os.getpid())))
"""
        probe=subprocess.run([sys.executable,'-B','-c',script],capture_output=True,check=True,
                             creationflags=subprocess.CREATE_NO_WINDOW,timeout=15)
        self.assertEqual(json.loads(probe.stdout),{'console':False,'foreground':False})

    def test_startup_workers_do_not_create_consoles(self):
        import solver
        with (tempfile.TemporaryDirectory() as tmp,
              patch.object(solver,'ROOT',Path(tmp)),
              patch.object(solver.os,'chdir'),patch.dict(solver.os.environ,WOWS_GAME_ROOT=tmp),
              patch.object(sys,'argv',['solver.py','start']),
              patch('wows_autopilot.service_guard.own_children'),patch.object(solver,'run') as run,
              patch.object(solver.subprocess,'Popen') as popen):
            (Path(tmp)/'output').mkdir()
            popen.return_value.poll.side_effect=[0,None]
            solver.main()
            self.assertEqual(run.call_count,1)
            self.assertEqual(popen.call_count,2)
            for call in (*run.call_args_list,*popen.call_args_list):
                self.assertEqual(call.kwargs['creationflags'],subprocess.CREATE_NO_WINDOW)

    def test_same_window_required_before_and_after_rebinding(self):
        from tools import auto_task_daemon as daemon
        d=object.__new__(daemon.Daemon)
        d.note=Mock()
        with (patch.object(daemon,'user') as user,
              patch.object(daemon,'bound_game_window',return_value=True),
              patch.object(daemon,'read_json') as read,
              patch.object(daemon.subprocess,'run') as run):
            run.return_value.returncode=0
            user.GetForegroundWindow.side_effect=[12,77]
            self.assertFalse(d.rebind((12,333)))
            self.assertEqual(run.call_args.kwargs['creationflags'],subprocess.CREATE_NO_WINDOW)
            read.assert_not_called()
            user.GetForegroundWindow.side_effect=None
            user.GetForegroundWindow.return_value=12
            for ident,ok in [(None,False),({'hwnd':77,'pid':333},False),
                             ({'hwnd':12,'pid':334},False),({'hwnd':12,'pid':333},True)]:
                read.return_value=ident
                self.assertEqual(d.rebind((12,333)),ok)
            user.SetForegroundWindow.assert_not_called()

    def test_console_foreground_guard_does_not_write_global_desktop_settings(self):
        from tools import auto_task_daemon as daemon
        def tid(h,pid):
            if pid is not None:pid._obj.value=50
            return h
        with (patch.object(daemon,'user') as user,patch.object(daemon,'kernel') as kernel,
              patch.object(daemon,'console_session',return_value=True),
              patch.object(daemon,'local_process',return_value=True)):
            user.GetWindowThreadProcessId.side_effect=tid
            user.GetForegroundWindow.return_value=11
            kernel.GetCurrentThreadId.return_value=8
            user.IsIconic.return_value=False
            daemon.bring_to_front(22,50)
            user.SystemParametersInfoW.assert_not_called()

    def test_failed_focus_request_does_not_increment_recovery_count(self):
        from tools import auto_task_daemon as daemon
        with (patch.object(daemon,'game_window',return_value=(12,333)),
              patch.object(daemon.threading,'Thread'),patch.object(daemon,'OperatorInput'),
              patch.object(daemon,'user') as user,patch.object(daemon,'bring_to_front',return_value=True),
              patch.object(daemon,'bound_game_window',return_value=True)):
            d=daemon.Daemon()
            d.note=Mock()
            d.session='s'
            d.run_seen=d.halt_seen=0
            d.state=Mock(return_value={'session':'s','guard':True,'in_battle':False})
            d.outside_intervention=Mock(return_value=None)
            d.start_task(dict(count=1),'window')
            d.next_launch=float('inf')
            user.GetForegroundWindow.return_value=77
            d.step()
            self.assertEqual((d.focus_attempts,d.focus_restores),(1,0))
            user.GetForegroundWindow.return_value=12
            d.step()
            self.assertEqual((d.focus_attempts,d.focus_restores),(2,1))
