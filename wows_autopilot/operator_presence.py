"""The operator's own mouse clicks, told apart from ours (user 2026-12-13).

Before queue submission or after a battle, any mouse click of the operator --
interrupts the automatic task; key presses, the wheel and pointer movement do not (the configured hotkey has a separate task stop role outside combat). Every mouse click goes through SendInput,
which the system marks as injected (LLMHF_INJECTED in the low-level hook data); the operator's input
(local, or through the Hyper-V console) carries no such mark.

The watch is display-free and read-only: the hooks always pass every event on unchanged.
"""
import ctypes as C
import json
import threading
import time
from ctypes import wintypes as W
from pathlib import Path

from .operator_keys import Binding, DEFAULT_VK, name

WH_MOUSE_LL = 14
LLMHF_INJECTED, LLMHF_LOWER_IL_INJECTED = 0x01, 0x02
WM_QUIT = 0x12

INSERT_VK = DEFAULT_VK
F12_VK = 0x7B
MOUSE_DOWN = {0x201: 'left_click', 0x204: 'right_click', 0x207: 'middle_click', 0x20B: 'extra_click'}
LRESULT = C.c_ssize_t
HOOKPROC = C.WINFUNCTYPE(LRESULT, C.c_int, W.WPARAM, W.LPARAM)


class MSLLHOOKSTRUCT(C.Structure):
    _fields_ = [('pt', W.POINT), ('mouseData', W.DWORD), ('flags', W.DWORD), ('time', W.DWORD),
                ('dwExtraInfo', C.c_size_t)]


def mouse_interaction(message, flags):
    """Click kind for an operator mouse button press; None for movement, wheel, releases and injected input."""
    if flags & (LLMHF_INJECTED | LLMHF_LOWER_IL_INJECTED):
        return None
    return MOUSE_DOWN.get(message)


class TaskStopKeys:
    """Latch a takeover edge by phase. Never resample a held key as a new press."""
    def __init__(self, binding_path=None):
        self.binding=Binding(binding_path)
        self.key_name=name(self.binding.vk)
        self.signal=threading.Event()
        self.reason=None

    def poll(self,user,active,outside,*,battle_edge=None):
        if not active and not self.binding.down:
            return
        edge=self.binding.pressed(user)
        if not active:return
        if user.GetAsyncKeyState(F12_VK) & 0x8000:
            self.reason='F12'
        elif edge:
            in_menu=outside()
            if in_menu is None:return
            if not in_menu and battle_edge is not None:
                battle_edge()
            if self.signal.is_set():return
            self.key_name=name(self.binding.vk)
            self.reason=self.key_name if in_menu else 'battle_toggle'
        else:
            return
        self.signal.set()

    def consume(self):
        if not self.signal.is_set():return None
        key=self.reason
        self.signal.clear()
        return key


class OperatorInput:
    """Latest operator interaction, recorded by low-level hooks on a dedicated thread."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._lock = threading.Lock()
        self._last = None
        self.client_click = None
        self._thread = None
        self._thread_id = None
        self._ready = threading.Event()
        self.error = None

    def record(self, kind, detail=None):
        with self._lock:
            self._last = {'at': self.clock(), 'kind': kind, 'detail': detail}

    def since(self, moment):
        """The latest operator interaction at or after `moment`, else None."""
        with self._lock:
            last = self._last
        return dict(last) if last is not None and last['at'] >= moment else None

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name='operator-input', daemon=True)
            self._thread.start()
            self._ready.wait(2)
        if self.error:
            raise OSError(self.error)
        return self

    def close(self):
        if self._thread_id:
            C.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        if self._thread is not None:
            self._thread.join(2)

    def _run(self):
        user = C.WinDLL('user32', use_last_error=True)
        kernel = C.WinDLL('kernel32', use_last_error=True)
        user.SetWindowsHookExW.argtypes = [C.c_int, HOOKPROC, W.HINSTANCE, W.DWORD]
        user.SetWindowsHookExW.restype = W.HHOOK
        user.CallNextHookEx.argtypes = [W.HHOOK, C.c_int, W.WPARAM, W.LPARAM]
        user.CallNextHookEx.restype = LRESULT
        user.UnhookWindowsHookEx.argtypes = [W.HHOOK]
        user.GetMessageW.argtypes = [C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT]
        kernel.GetModuleHandleW.restype = W.HMODULE

        def on_mouse(code, message, data):
            try:
                if code >= 0:
                    event = C.cast(data, C.POINTER(MSLLHOOKSTRUCT)).contents
                    kind = mouse_interaction(message, event.flags)
                    if kind:
                        xy = (int(event.pt.x), int(event.pt.y))
                        # Classify at mouse-down: the window may have moved
                        # by the time the task thread sees the event.
                        try:
                            inside = self.client_click is None or self.client_click(xy)
                        except Exception:
                            inside = True  # an unknown click still yields to the operator
                        if inside:
                            self.record(kind, xy)
            except Exception:
                pass
            return user.CallNextHookEx(None, code, message, data)

        procedure = HOOKPROC(on_mouse)
        module = kernel.GetModuleHandleW(None)
        hooks = [user.SetWindowsHookExW(WH_MOUSE_LL, procedure, module, 0)]
        self._thread_id = kernel.GetCurrentThreadId()
        if not all(hooks):
            self.error = 'low-level hook unavailable (%d)' % C.get_last_error()
            for hook in hooks:
                if hook:
                    user.UnhookWindowsHookEx(hook)
            self._ready.set()
            return
        self._ready.set()
        message = W.MSG()
        try:
            while user.GetMessageW(C.byref(message), None, 0, 0) > 0:
                pass
        finally:
            for hook in hooks:
                user.UnhookWindowsHookEx(hook)


def auto_task_stop(root):
    """The automatic task's stop request (output/auto-task-stop.json), or None."""
    path = Path(root)/'output/auto-task-stop.json'
    try:
        value = json.loads(path.read_bytes())
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {'reason': 'unreadable stop request'}
    return value if isinstance(value, dict) else {'reason': 'stop requested'}
