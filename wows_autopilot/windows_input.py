"""Explicit local Win32 input backend, not started automatically.

Uses documented SendInput only. No game memory reads, hooks, DLL injection,
driver installation, anti-cheat changes, or background-window message injection.
Importing this module does not load User32 or emit inputs.
"""
from __future__ import annotations

import ctypes as C
import os
import threading
import time
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import PureWindowsPath
from .consumable_keys import CONSUMABLE_VK


DWORD, LONG, WORD = C.c_uint32, C.c_int32, C.c_uint16
ULONG_PTR = C.c_size_t


class MOUSEINPUT(C.Structure):
    _fields_ = [('dx', LONG), ('dy', LONG), ('mouseData', DWORD), ('dwFlags', DWORD),
                ('time', DWORD), ('dwExtraInfo', ULONG_PTR)]


class KEYBDINPUT(C.Structure):
    _fields_ = [('wVk', WORD), ('wScan', WORD), ('dwFlags', DWORD), ('time', DWORD), ('dwExtraInfo', ULONG_PTR)]


class HARDWAREINPUT(C.Structure):
    _fields_ = [('uMsg', DWORD), ('wParamL', WORD), ('wParamH', WORD)]


class INPUTUNION(C.Union):
    _fields_ = [('mi', MOUSEINPUT), ('ki', KEYBDINPUT), ('hi', HARDWAREINPUT)]


class INPUT(C.Structure):
    _anonymous_ = ('data',)
    _fields_ = [('type', DWORD), ('data', INPUTUNION)]


class RECT(C.Structure):
    _fields_ = [('left', LONG), ('top', LONG), ('right', LONG), ('bottom', LONG)]


class GUITHREADINFO(C.Structure):
    _fields_ = [('cbSize', DWORD), ('flags', DWORD)] + [
        (key,C.c_void_p) for key in ('hwndActive','hwndFocus','hwndCapture','hwndMenuOwner','hwndMoveSize','hwndCaret')
    ] + [('rcCaret',RECT)]


class POINT(C.Structure):
    _fields_ = [('x', LONG), ('y', LONG)]


KEYS = {key: ord(key.upper()) for key in 'wasdqertyu1234xpcmh'}
KEYS.update({'ctrl': 0x11, 'shift': 0x10, 'escape': 0x1B})
KEYS.update({'alt': 0x12, 'f4': 0x73})
CTRL_HOVER_MS = 35


class InputFocusUnavailable(RuntimeError):
    """The window exists but is not the foreground input recipient."""


class ForegroundUnavailable(InputFocusUnavailable):
    """The bound game temporarily lost foreground; discard any pre-press screen measurement."""


class OperatorTakeover(InputFocusUnavailable):
    """A new manual interval invalidates every old input, even after a quick toggle back."""


class ViewportChanged(InputFocusUnavailable):
    """Transient input hold. The caller must verify new HUD observations."""
    def __init__(self, candidate):
        super().__init__('window geometry changed; awaiting HUD confirmation')
        self.candidate = candidate


class InputPreconditionRejected(ValueError):
    """Explicit pure-validation veto before the next native input down.

    This cancels the current action, not the input owner's independent recovery
    authority. Only a pre-press callback may use it for a known precondition
    rejection. It is not for focus, emergency-stop, transport, or cleanup errors.
    """


@dataclass(frozen=True)
class WindowBinding:
    hwnd: int
    pid: int
    executable: str
    width: int
    height: int
    dpi: int | None = None
    coordinate_space: str | None = None

    def __post_init__(self):
        if self.dpi is None and self.coordinate_space is None:return
        if type(self.dpi) is not int or self.dpi <= 0 or self.coordinate_space != 'physical_client_pixels':
            raise ValueError('complete physical client/DPI binding required')


def configure_thread_dpi_api(user):
    """Declare native signatures; does not change process, game or system DPI."""
    user.SetThreadDpiAwarenessContext.argtypes=[C.c_void_p]
    user.SetThreadDpiAwarenessContext.restype=C.c_void_p
    user.GetDpiForWindow.argtypes=[C.c_void_p]
    user.GetDpiForWindow.restype=C.c_uint


@contextmanager
def physical_client_coordinates(user):
    """Temporarily make only this caller's Win32 coordinate reads PMv2-aware."""
    previous=user.SetThreadDpiAwarenessContext(-4)  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
    if not previous:raise RuntimeError('physical coordinate thread DPI context unavailable')
    try:
        yield
    finally:
        if not user.SetThreadDpiAwarenessContext(previous):
            raise RuntimeError('previous thread DPI context could not be restored')


def physical_client_metrics(user, hwnd):
    """Resample size and DPI together. Caller must verify ownership before use."""
    with physical_client_coordinates(user):
        rect=RECT()
        if not user.GetClientRect(hwnd,C.byref(rect)):
            raise RuntimeError('game client rectangle unavailable')
        dpi=user.GetDpiForWindow(hwnd)
        if not dpi or min(rect.right,rect.bottom)<=0:
            raise RuntimeError('physical game client dimensions or DPI unavailable')
        return rect.right,rect.bottom,dpi


def absolute_coordinates(x, y, desktop):
    left, top, width, height = desktop
    if width <= 1 or height <= 1 or not left <= x < left + width or not top <= y < top + height:
        raise ValueError('point outside virtual desktop')
    return round((x - left) * 65535 / (width - 1)), round((y - top) * 65535 / (height - 1))


def process_integrity(pid):
    """Read the mandatory integrity RID with query-only handles. No account data."""
    kernel=C.WinDLL('kernel32',use_last_error=True)
    security=C.WinDLL('advapi32',use_last_error=True)
    handle=C.c_void_p
    kernel.OpenProcess.argtypes=[DWORD,C.c_int,DWORD]
    kernel.OpenProcess.restype=handle
    kernel.CloseHandle.argtypes=[handle]
    security.OpenProcessToken.argtypes=[handle,DWORD,C.POINTER(handle)]
    security.GetTokenInformation.argtypes=[handle,C.c_int,handle,DWORD,C.POINTER(DWORD)]
    security.GetSidSubAuthorityCount.argtypes=[handle]
    security.GetSidSubAuthorityCount.restype=C.POINTER(C.c_ubyte)
    security.GetSidSubAuthority.argtypes=[handle,DWORD]
    security.GetSidSubAuthority.restype=C.POINTER(DWORD)
    process=kernel.OpenProcess(0x1000,False,pid)
    if not process:return None
    token=handle()
    try:
        if not security.OpenProcessToken(process,0x8,C.byref(token)):return None
        size=DWORD()
        security.GetTokenInformation(token,25,None,0,C.byref(size))  # TokenIntegrityLevel
        if not 0<size.value<=4096:return None
        label=C.create_string_buffer(size.value)
        if not security.GetTokenInformation(token,25,label,size,C.byref(size)):return None
        sid=handle.from_buffer(label).value
        if not sid:return None
        count=security.GetSidSubAuthorityCount(sid)
        if not count or not count[0]:return None
        rid=security.GetSidSubAuthority(sid,count[0]-1)
        return rid[0] if rid else None
    finally:
        if token.value:kernel.CloseHandle(token)
        kernel.CloseHandle(process)


class Win32Backend:
    """Construct only for explicitly selected current game window."""
    def __init__(self, binding: WindowBinding, *, stop_on_escape=False):
        if type(stop_on_escape) is not bool:
            raise ValueError('explicit Escape emergency-stop mode must be boolean')
        if os.name != 'nt':
            raise RuntimeError('Windows only')
        if PureWindowsPath(binding.executable).name.lower() != 'worldofwarships64.exe':
            raise ValueError('only a WorldOfWarships64 window may be targeted')
        from .windows_session import local_process
        if not local_process(binding.pid):
            raise RuntimeError('game must belong to this Windows session')
        self.binding = binding
        self.input_levels=(process_integrity(os.getpid()),process_integrity(binding.pid))
        self.watch_viewport = False
        self.viewport_dirty = False
        # Supervised menu helpers may intentionally press Escape. Autonomous
        # runners opt in, so Escape is checked throughout a native sequence.
        self.stop_on_escape = stop_on_escape
        self.user = C.WinDLL('user32', use_last_error=True)
        self.kernel = C.WinDLL('kernel32', use_last_error=True)
        for name, args, result in [
            ('GetForegroundWindow', [], C.c_void_p),
            ('GetGUIThreadInfo', [DWORD,C.POINTER(GUITHREADINFO)], C.c_int),
            ('ShowWindowAsync', [C.c_void_p,C.c_int], C.c_int),
            ('SetForegroundWindow', [C.c_void_p], C.c_int),
            ('IsWindow', [C.c_void_p], C.c_int),
            ('IsWindowVisible', [C.c_void_p], C.c_int),
            ('IsIconic', [C.c_void_p], C.c_int),
            ('GetWindowThreadProcessId', [C.c_void_p, C.POINTER(DWORD)], DWORD),
            ('GetClientRect', [C.c_void_p, C.POINTER(RECT)], C.c_int),
            ('ClientToScreen', [C.c_void_p, C.POINTER(POINT)], C.c_int),
            ('GetCursorPos', [C.POINTER(POINT)], C.c_int),
            ('WindowFromPoint', [POINT], C.c_void_p),
            ('GetAncestor', [C.c_void_p, C.c_uint], C.c_void_p),
            ('GetSystemMetrics', [C.c_int], C.c_int),
            ('MapVirtualKeyW', [C.c_uint, C.c_uint], C.c_uint),
            ('SendInput', [C.c_uint, C.POINTER(INPUT), C.c_int], C.c_uint),
            ('GetAsyncKeyState', [C.c_int], C.c_int16),
        ]:
            method = getattr(self.user, name)
            method.argtypes, method.restype = args, result
        self.kernel.OpenProcess.argtypes = [DWORD, C.c_int, DWORD]
        self.kernel.OpenProcess.restype = C.c_void_p
        self.kernel.QueryFullProcessImageNameW.argtypes = [C.c_void_p, DWORD, C.c_wchar_p, C.POINTER(DWORD)]
        self.kernel.QueryFullProcessImageNameW.restype = C.c_int
        self.kernel.CloseHandle.argtypes = [C.c_void_p]
        self.kernel.CloseHandle.restype = C.c_int
        if binding.coordinate_space == 'physical_client_pixels':configure_thread_dpi_api(self.user)

    def after_client_reload(self):
        """Before a new menu owner starts, recheck even a retained HWND."""
        prior=self.binding
        pid=DWORD()
        same=False
        if self.user.IsWindow(prior.hwnd):
            self.user.GetWindowThreadProcessId(prior.hwnd,C.byref(pid))
            same=pid.value==prior.pid
        hwnd=self.user.GetForegroundWindow()
        if same and (hwnd!=prior.hwnd or self.user.IsIconic(prior.hwnd)):
            raise ForegroundUnavailable('game lost focus; waiting for foreground')
        if not hwnd:raise RuntimeError('no foreground game window after client reload')
        self.user.GetWindowThreadProcessId(hwnd,C.byref(pid))
        if same and pid.value!=prior.pid:
            raise RuntimeError('window process identity changed')
        w,h,dpi=physical_client_metrics(self.user,hwnd)
        candidate=WindowBinding(hwnd,pid.value,prior.executable,w,h,dpi,'physical_client_pixels')
        if candidate==prior:
            self.assert_target()
            return self
        backend=Win32Backend(candidate,stop_on_escape=self.stop_on_escape)
        backend.assert_target()
        return backend

    def assert_target(self):
        with self._coordinate_context():
            self._assert_target_in_context()

    def _coordinate_context(self):
        return (physical_client_coordinates(self.user) if self.binding.coordinate_space == 'physical_client_pixels'
                else nullcontext())

    def _assert_target_in_context(self):
        b = self.binding
        if not self.user.IsWindow(b.hwnd):
            raise RuntimeError('game window unavailable')
        if self.user.GetAsyncKeyState(0x7B) & 0x8000:  # F12 emergency stop
            raise RuntimeError('F12 emergency stop')
        if self.stop_on_escape and self.user.GetAsyncKeyState(0x1B) & 0x8000:
            raise RuntimeError('Escape emergency stop')
        if (self.user.GetForegroundWindow() != b.hwnd or self.user.IsIconic(b.hwnd)
                or not self.user.IsWindowVisible(b.hwnd)):
            raise ForegroundUnavailable('game lost focus; waiting for foreground')
        pid = DWORD()
        self.user.GetWindowThreadProcessId(b.hwnd, C.byref(pid))
        if pid.value != b.pid:
            raise RuntimeError('window process identity changed')
        handle = self.kernel.OpenProcess(0x1000, False, pid.value)
        if not handle:
            raise RuntimeError('cannot verify game executable')
        try:
            length = DWORD(32768)
            buffer = C.create_unicode_buffer(length.value)
            if not self.kernel.QueryFullProcessImageNameW(handle, 0, buffer, C.byref(length)):
                raise RuntimeError('cannot verify game executable path')
            if PureWindowsPath(buffer.value) != PureWindowsPath(b.executable):
                raise RuntimeError('game executable path changed')
        finally:
            self.kernel.CloseHandle(handle)
        rect = RECT()
        if not self.user.GetClientRect(b.hwnd, C.byref(rect)):
            raise RuntimeError('cannot read game dimensions')
        physical = b.coordinate_space == 'physical_client_pixels'
        dpi = self.user.GetDpiForWindow(b.hwnd) if physical else None
        resized = rect.right != b.width or rect.bottom != b.height
        if physical and getattr(self,'watch_viewport',False):
            if not resized and dpi == b.dpi and not self.viewport_dirty:
                return
            self.viewport_dirty = True
            if min(rect.right,rect.bottom,dpi)<=0:
                raise InputFocusUnavailable('physical viewport temporarily unavailable')
            raise ViewportChanged(WindowBinding(b.hwnd,b.pid,b.executable,rect.right,rect.bottom,dpi,b.coordinate_space))
        if resized:
            raise RuntimeError('game dimensions changed; observation mapping expired')
        if physical and dpi != b.dpi:
            raise RuntimeError('game window DPI changed; observation mapping expired')

    def keyboard_focus(self):
        # Record only ownership booleans. Do not collect other windows or keys.
        b=self.binding
        pid=DWORD()
        tid=self.user.GetWindowThreadProcessId(b.hwnd,C.byref(pid))
        if not tid or pid.value!=b.pid:return {'available':False}
        info=GUITHREADINFO();info.cbSize=C.sizeof(info)
        if not self.user.GetGUIThreadInfo(tid,C.byref(info)):return {'available':False}
        return dict(available=True,foreground=self.user.GetForegroundWindow()==b.hwnd,
                    active=info.hwndActive==b.hwnd,focus=info.hwndFocus==b.hwnd,
                    menu=bool(info.hwndMenuOwner),caret=bool(info.hwndCaret))

    def refresh_game_activation(self):
        """One bounded deactivate/restore cycle for the verified game only.

        No Alt-Tab, synthetic clicks, global focus settings or interaction with
        another app. The caller must replan on fresh observations afterwards.
        """
        self.assert_target()
        b=self.binding
        before=self.keyboard_focus()
        if not before.get('available') or before.get('menu') or before.get('caret'):
            return dict(before=before,attempted=False)
        from .duty_ime import recover_after_missed_input
        ime=recover_after_missed_input(b)
        if ime=='closed':
            # Do not cycle an activated window after changing its input mode.
            # The next step still needs a new HUD or result observation.
            return dict(before=before,attempted=True,minimized=False,restored=True,
                        after=self.keyboard_focus(),ime=ime)
        from .duty_handoff import DutyHandoff
        owner=DutyHandoff.attached()
        try:
            if owner:owner.set_reactivating(True)
            return dict(self._refresh_bound_game(b,before),ime=ime)
        finally:
            if owner:
                owner.set_reactivating(False)
                owner.close()

    def _refresh_bound_game(self,b,before):
        if not self.user.ShowWindowAsync(b.hwnd,6):  # SW_MINIMIZE
            return dict(before=before,attempted=False)
        def wait_iconic(expected):
            deadline=time.monotonic()+.45
            while time.monotonic()<deadline:
                if bool(self.user.IsIconic(b.hwnd))==expected:return True
                time.sleep(.01)
            return False
        try:
            minimized=wait_iconic(True)
            # IsIconic alone may flip twice between client input pumps. Let
            # the game actually lose activation before asking it to resume.
            # Never send a key or click during this transition.
            lost=False
            if minimized:
                deadline=time.monotonic()+.55
                while time.monotonic()<deadline:
                    if self.user.GetForegroundWindow()!=b.hwnd:
                        lost=True
                        time.sleep(.25)
                        break
                    time.sleep(.015)
        finally:
            pid=DWORD()
            self.user.GetWindowThreadProcessId(b.hwnd,C.byref(pid))
            if pid.value!=b.pid:raise RuntimeError('game changed during activation recovery')
            self.user.ShowWindowAsync(b.hwnd,9)  # SW_RESTORE
        restored=wait_iconic(False)
        if restored and self.user.GetForegroundWindow()!=b.hwnd:self.user.SetForegroundWindow(b.hwnd)
        return dict(attempted=True,minimized=minimized,deactivated=lost,restored=restored,
                    before=before,after=self.keyboard_focus())

    def cursor_at_client_point(self, position, *, require_owner=False):
        """Sample once in physical coordinates. Never record desktop coordinates."""
        hwnd=self.binding.hwnd
        with self._coordinate_context():
            expected=POINT(*position)
            actual=POINT()
            if not self.user.ClientToScreen(hwnd,C.byref(expected)) or not self.user.GetCursorPos(C.byref(actual)):
                return None
            if abs(actual.x-expected.x)>1 or abs(actual.y-expected.y)>1:
                return False
            if not require_owner:return True
            child=self.user.WindowFromPoint(actual)
            if not child or self.user.GetAncestor(child,2)!=hwnd:
                raise InputFocusUnavailable('menu point covered by another window')
            return True

    def menu_origin(self):
        with self._coordinate_context():
            point=POINT()
            if not self.user.ClientToScreen(self.binding.hwnd,C.byref(point)):
                raise RuntimeError('client coordinate conversion failed')
            return point.x,point.y

    def menu_cursor_matches(self, position):
        """For menus an unavailable cursor or covered button must prevent the press."""
        matched=self.cursor_at_client_point(position,require_owner=True)
        if matched is None:raise RuntimeError('cannot verify menu cursor')
        return matched

    def send(self, event, *values):
        packet = INPUT()
        if event in ('key_down', 'key_up'):
            key = values[0]
            from .battle_keys import NATIVE_KEYS,EXTENDED
            vk=KEYS[key] if key in KEYS else NATIVE_KEYS[key]
            scan = self.user.MapVirtualKeyW(vk,0)
            if not scan:
                raise ValueError('no scan code mapping')
            packet.type = 1
            packet.ki = KEYBDINPUT(0, scan, 0x8 | int(key in EXTENDED) | (0x2 if event == 'key_up' else 0), 0, 0)
        else:
            packet.type = 0
            if event == 'move_absolute':
                x, y = values
                if not 0 <= x < self.binding.width or not 0 <= y < self.binding.height:
                    raise ValueError('point outside observed game client')
                with self._coordinate_context():
                    point = POINT(round(x), round(y))
                    if not self.user.ClientToScreen(self.binding.hwnd, C.byref(point)):
                        raise RuntimeError('client coordinate conversion failed')
                    desktop = tuple(self.user.GetSystemMetrics(index) for index in (76, 77, 78, 79))
                    dx, dy = absolute_coordinates(point.x, point.y, desktop)
                packet.mi = MOUSEINPUT(dx, dy, 0, 0x1 | 0x8000 | 0x4000, 0, 0)
            elif event == 'move_relative':
                dx, dy = values
                packet.mi = MOUSEINPUT(dx, dy, 0, 0x1, 0, 0)
            elif event=='scope_notch':
                if len(values)!=1 or type(values[0]) is not int or values[0] not in (-2,-1,1,2):
                    raise ValueError('bounded signed scope step required')
                packet.mi=MOUSEINPUT(0,0,(120*values[0])&0xffffffff,0x0800,0,0)
            elif event in ('mouse_down', 'mouse_up'):
                buttons={'left':(2,4,0),'right':(8,16,0),'middle':(32,64,0),
                         'x1':(128,256,1),'x2':(128,256,2)}
                if len(values)!=1 or values[0] not in buttons:
                    raise ValueError('unsupported mouse button')
                press,release,extra=buttons[values[0]]
                packet.mi=MOUSEINPUT(0,0,extra,press if event=='mouse_down' else release,0,0)
            else:
                raise ValueError('unknown input event')
        if self.user.SendInput(1, C.byref(packet), C.sizeof(INPUT)) != 1:
            raise RuntimeError('SendInput did not insert the event; input outcome unverified')


class BoundedInput:
    """Single action owner; short pulses; releases held inputs on every exit path.

Backend.assert_target is checked before each non-release event and each wait tick.
Native event insertion still has an unavoidable focus-change race; release events
are always attempted even after focus loss to avoid leaving a modifier held.
"""
    def __init__(self, backend, clock=time.monotonic, sleep=time.sleep, *, independent_pulses=False):
        levels=getattr(backend,'input_levels',None)
        if isinstance(levels,tuple):
            caller,client=levels
            if caller is not None and client is not None and caller<client:
                raise RuntimeError('Game input unavailable: controller integrity below game. '
                                   '请以普通权限重新启动游戏启动器与客户端。')
        self.backend, self.clock, self.sleep = backend, clock, sleep
        self.cancel = threading.Event()
        self.lock = threading.Lock()
        self.held = []
        self._precondition_rejection = None

        # Only the existing owner performs key-down. The timer owns key-up
        # for latched helm and consumable keys, never a mouse/modifier action.
        self.independent_pulses = independent_pulses
        self.operator_control = None
        self.operator_epoch = 0
        self._pulse_condition = threading.Condition()
        self._pulse_deadlines = {}
        self._release_thread = None
        self._pulse_error = None
        self._failed_key_ups = set()
        self.battle_keys=None

    def _deliver(self,event,*values):
        # Keep logical controls through independent helm queues. Resolve
        # the key-up from its own physical key-down even after a remap.
        if self.battle_keys is not None and event in ('key_down','mouse_down','key_up','mouse_up'):
            return self.battle_keys.send(self.backend,event,values[0],self.operator_control)
        return self.backend.send(event,*values)

    def observed_pulse(self,binding,duration,*,before_press):
        if self.battle_keys is None:
            return self.key_pulse(binding['key'],duration,before_press=before_press)
        token=self.battle_keys.slot(binding)
        if not callable(before_press) or not .01<=duration<=.25:raise ValueError('invalid bound key pulse')
        def perform():
            if self.independent_pulses:self._pulse_down(token,duration,before_press)
            else:
                self._down('key',token,before_press)
                self._wait(duration)
        self._action(perform)

    def _release_due(self, *, all_keys=False):
        # Caller holds _pulse_condition. Remove before sending so stop and a
        # timer tick cannot double-release the same key.
        # Cleanup must still release keys if the injected clock failed.
        now = None if all_keys else self.clock()
        for key, deadline in list(self._pulse_deadlines.items()):
            if not all_keys and deadline > now:
                continue
            del self._pulse_deadlines[key]
            try:
                self._deliver('key_up', key)
            except Exception as error:
                self._failed_key_ups.add(key)
                self._pulse_error = error
                self.cancel.set()

    def _release_loop(self):
        with self._pulse_condition:
            try:
                while self._pulse_deadlines:
                    self._release_due()
                    if not self._pulse_deadlines or self.cancel.is_set():
                        break
                    if self.operator_control is not None and self.operator_control.ownership()!=(False,self.operator_epoch):
                        break
                    try:
                        self.backend.assert_target()
                    except InputFocusUnavailable:
                        break
                    except Exception as error:
                        self._pulse_error = error
                        self.cancel.set()
                        break
                    delay = min(self._pulse_deadlines.values()) - self.clock()
                    self._pulse_condition.wait(timeout=max(0., min(.01, delay)))
            except Exception as error:
                self._pulse_error = error
                self.cancel.set()
            finally:
                self._release_due(all_keys=True)
                self._release_thread = None
                self._pulse_condition.notify_all()

    def _drain_pulses(self):
        with self._pulse_condition:
            self._release_due(all_keys=True)
            self._pulse_condition.notify_all()
            # One cleanup retry per failed key-up. No new key-down may follow
            # an ambiguous transport failure, even if the retry succeeds.
            failed, self._failed_key_ups = self._failed_key_ups, set()
            for key in failed:
                try:
                    self._deliver('key_up', key)
                except Exception as error:
                    self._pulse_error = error
            if self._pulse_error is not None:
                raise RuntimeError('independent key release or focus check failed') from self._pulse_error

    def held_helm_axes(self):
        """Physical holds only. ACKs and navigation permission remain separate."""
        with self._pulse_condition:
            axes = set()
            if self._pulse_deadlines.keys() & {'w', 's'}:
                axes.add('telegraph')
            if self._pulse_deadlines.keys() & {'q', 'e'}:
                axes.add('rudder')
            return frozenset(axes)

    def _pulse_down(self, key, duration, before_press):
        with self._pulse_condition:
            self._release_due()
            conflicts = {'w':'s', 's':'w', 'q':'e', 'e':'q'}
            if key in self._pulse_deadlines or conflicts.get(key) in self._pulse_deadlines:
                error = InputPreconditionRejected('same control axis still held')
                self._precondition_rejection = error
                raise error
            self._down('key', key, before_press)
            # Until transferred to the timer, normal action cleanup owns the key.
            self._pulse_deadlines[key] = self.clock() + duration
            self.held.pop()
            if self._release_thread is None:
                thread = threading.Thread(target=self._release_loop, name='game-key-release', daemon=True)
                try:
                    thread.start()
                except Exception:
                    self._release_due(all_keys=True)
                    raise
                self._release_thread = thread
            self._pulse_condition.notify_all()

    def check(self):
        if self.cancel.is_set():
            raise RuntimeError('input stopped')
        try:
            self.backend.assert_target()
        except InputFocusUnavailable:
            self._drain_pulses()
            raise
        except Exception:
            self.cancel.set()
            self._drain_pulses()
            raise

    def confirm_viewport(self, candidate):
        """Commit a HUD-confirmed resize only after the physical checks still agree."""
        if not self.backend.watch_viewport or not self.lock.acquire(blocking=False):
            raise RuntimeError('no idle viewport owner')
        try:
            with self._pulse_condition:
                if self.held or self._pulse_deadlines or self._pulse_error or self.cancel.is_set():
                    raise RuntimeError('viewport change requires released active owner')
                current=self.backend.binding
                try:
                    self.backend.assert_target()
                except ViewportChanged as error:
                    current=error.candidate
                if candidate!=current:
                    return False
                self.backend.binding=current
                self.backend.viewport_dirty=False
                return True
        finally:
            self.lock.release()

    def _send_active(self, event, *values):
        # Key-up and mouse-up deliberately bypass this gate. Never append a
        # held key before checking ownership: it could belong to the operator.
        control=self.operator_control
        with (control.automatic_permit(self.operator_epoch) if control is not None else nullcontext(True)) as allowed:
            if not allowed:raise OperatorTakeover('manual input owner changed')
            if event in ('key_down','mouse_down'):
                self.held.append((event[:-5],values[0]))
            self._deliver(event,*values)

    def _down(self, kind, value, before_send=None):
        self.check()
        if before_send is not None:
            try:
                before_send()
            except InputPreconditionRejected as error:
                # Mark the origin, not merely the class. A backend accidentally
                # raising this same type after insertion is still a hard stop.
                self._precondition_rejection = error
                raise
            # Validation callbacks must not be able to stop the owner or lose
            # focus and then return into an unchecked native mouse-down.
            self.check()
        self._send_active(kind + '_down', value)

    def _wait(self, duration):
        deadline = self.clock() + duration
        while self.clock() < deadline:
            self.check()
            if self.operator_control is not None and self.operator_control.ownership()!=(False,self.operator_epoch):
                raise OperatorTakeover('manual input owner changed')
            self.sleep(min(.01, max(0, deadline - self.clock())))

    def release_all(self):
        try:
            self._release_immediate()
        finally:
            self._drain_pulses()

    def _release_immediate(self):
        failures = []
        for kind, value in reversed(self.held):
            try:
                self._deliver(kind + '_up', value)
            except Exception as error:
                failures.append(str(error))
        self.held.clear()
        if failures:
            self.cancel.set()
            raise RuntimeError('input release failed: ' + '; '.join(failures))

    def _action(self, function):
        if not self.lock.acquire(blocking=False):
            raise RuntimeError('another input action is in progress')
        self._precondition_rejection = None
        try:
            self.check()
            try:
                function()
            except InputFocusUnavailable:
                raise
            except InputPreconditionRejected as error:
                if error is not self._precondition_rejection:
                    self.cancel.set()
                # Never clear an existing operator/focus/transport stop. The
                # failed action is not retried and held inputs are released.
                raise
            except Exception:
                self.cancel.set()
                raise
            finally:
                self._release_immediate()
        except InputFocusUnavailable:
            self._drain_pulses()
            raise
        finally:
            self._precondition_rejection = None
            self.lock.release()
            if self.cancel.is_set():
                self._drain_pulses()

    def key_pulse(self, key, duration=.06, *, before_press=None):
        mapped = key in CONSUMABLE_VK and before_press is not None
        if key not in KEYS and not mapped or not .01 <= duration <= .25:
            raise ValueError('unsupported key or pulse duration')
        if before_press is not None and not callable(before_press):
            raise ValueError('key check must be callable')
        if key == 'escape' and getattr(self.backend, 'stop_on_escape', False):
            raise ValueError('Escape is reserved for emergency stop in this input owner')
        def perform():
            if mapped and getattr(self.operator_control,'toggle_vk',None)==CONSUMABLE_VK[key]:
                raise InputPreconditionRejected('consumable key conflicts with current takeover key')
            if self.independent_pulses and (mapped or key in ('w','s','q','e','r','t','y')):
                self._pulse_down(key, duration, before_press)
            else:
                self._down('key', key, before_press)
                self._wait(duration)
        self._action(perform)

    def helm_pulses(self,keys,before_down,after_down,duration=.06):
        """Press independently authorized helm axes, sharing only the physical key dwell."""
        if (not 1<=len(keys)<=2 or any(k not in ('w','s','q','e') for k in keys)
                or len({k in ('w','s') for k in keys})!=len(keys) or not .01<=duration<=.25):
            raise ValueError('one step per helm axis required')
        def perform():
            for key in keys:
                if self.independent_pulses:
                    self._pulse_down(key, duration, lambda: before_down(key))
                else:
                    self._down('key',key,lambda:before_down(key))
                after_down(key)
            if not self.independent_pulses:
                self._wait(duration)
        self._action(perform)

    def click(self, position=None, ctrl=False, duration=.04, *, before_press=None, marker_feedback=None):
        """Run an optional nonblocking deadline check immediately before down.

        The check follows focus validation and any cursor/modifier waits. It
        must raise to reject input and must not perform I/O or wait itself.
        """
        if not .01<=duration<=.5:raise ValueError('click duration out of range')
        if marker_feedback is not None and (not ctrl or position is None or not .04<=duration<=.145):
            raise ValueError('feedback requires a bounded Ctrl marker click')
        if before_press is not None and not callable(before_press):raise ValueError('click check must be callable')
        if position is not None and (len(position) != 2 or any(not isinstance(v, (float, int)) for v in position)):
            raise ValueError('invalid click position')
        def perform():
            if ctrl:
                self._down('key', 'ctrl')
                self._wait(.04)  # game must enter cursor mode before the absolute move
            if position is not None:
                self.check()
                self._send_active('move_absolute', *position)
                # Give the guest a second frame to consume the marker hover.
                # The original before_press freshness gate is still required.
                self._wait(CTRL_HOVER_MS / 1000. if ctrl else .02)
            self._down('mouse', 'left', before_press)
            if marker_feedback is None:
                self._wait(duration)
            else:
                down=self.clock()
                self._wait(duration)
                # Only release timing changes. A reader cannot authorize a
                # press, repeat a click or extend a hold past the deadline.
                while self.clock()<down+.145 and marker_feedback.pending():
                    remaining=down+.145-self.clock()
                    if remaining<=0:break
                    self._wait(min(.007,remaining))
                marker_feedback.hold_ms=round((self.clock()-down)*1000,2)
            if ctrl:
                # Do not release Ctrl and LMB in the same guest tick. In case
                # of interruption _action still releases every outstanding key.
                self._deliver('mouse_up','left')
                self.held.pop()
                self._wait(.025)
        self._action(perform)

    def _click_sequence(self, count, position, ctrl, duration, interval, before_press, progress):
        """Bounded mouse sequence with one input owner and observable receipt.

        A confirmed down means the backend reported successful insertion, not
        that the game fired a gun. A transport exception can remain ambiguous.
        """
        if count not in (1, 2) or not .01 <= duration <= .1 or not .01 <= interval <= .1:
            raise ValueError('bounded single/double click timing required')
        if before_press is not None and not callable(before_press):
            raise ValueError('click check must be callable')
        if progress is not None and not isinstance(progress, dict):
            raise ValueError('click progress must be a dictionary')
        if position is not None and (len(position) != 2 or any(not isinstance(v, (float, int)) for v in position)):
            raise ValueError('invalid click position')
        receipt = progress if progress is not None else {}
        receipt.clear()
        dedicated=bool(count==2 and not ctrl and position is None and self.battle_keys
                       and 'salvo' in self.battle_keys.selected)
        kind,control=('key','@salvo') if dedicated else ('mouse','left')
        if dedicated:
            count=1
            receipt['native_salvo']=True
        receipt.update(requested_clicks=count, mouse_down_attempts=0,
                       mouse_downs_confirmed=0, mouse_ups_confirmed=0,
                       completed_clicks=0, sequence_complete=False,
                       transport_outcome_unverified=False, release_outcome_unverified=False)

        def check_press():
            if before_press is not None:
                before_press()
            receipt['mouse_down_attempts'] += 1

        def perform():
            if ctrl:
                self._down('key', 'ctrl')
                self._wait(.04)
            if position is not None:
                self.check()
                self._send_active('move_absolute', *position)
                self._wait(.02)
            for index in range(count):
                down_confirmed = False
                try:
                    try:
                        self._down(kind,control,check_press)
                    except OperatorTakeover:
                        # A revoked permit cannot have reached SendInput.
                        receipt['mouse_down_attempts']=receipt['mouse_downs_confirmed']
                        raise
                    down_confirmed = True
                    receipt['mouse_downs_confirmed'] += 1
                    self._wait(duration)
                finally:
                    # Releases deliberately do not require focus. Keep a failed
                    # release in held so _action's finally retries cleanup.
                    if (kind,control) in self.held:
                        self._deliver(kind+'_up',control)
                        self.held.remove((kind,control))
                        receipt['mouse_ups_confirmed'] += 1
                        if down_confirmed:
                            receipt['completed_clicks'] += 1
                if index + 1 < count:
                    self._wait(interval)
        try:
            self._action(perform)
        except Exception as error:
            receipt['transport_outcome_unverified'] = receipt['mouse_down_attempts'] > receipt['mouse_downs_confirmed']
            receipt['release_outcome_unverified'] = receipt['mouse_ups_confirmed'] < receipt['mouse_downs_confirmed']
            receipt['error'] = str(error)
            raise
        receipt['sequence_complete'] = True
        return receipt

    def click_with_progress(self, position=None, ctrl=False, duration=.04, *, before_press=None, progress=None):
        return self._click_sequence(1, position, ctrl, duration, .04, before_press, progress)

    def double_click(self, position=None, ctrl=False, duration=.04, interval=.04, *, before_press=None, progress=None):
        """Two down/up pairs under one lock; revalidate before EACH down."""
        return self._click_sequence(2, position, ctrl, duration, interval, before_press, progress)

    def scope_notch(self,direction,*,before_send):
        if type(direction) is not int or direction not in (-2,-1,1,2) or not callable(before_send):
            raise ValueError('bounded scope request and current view check required')
        def move():
            self.check()
            before_send()
            if self.battle_keys is None:
                self._send_active('scope_notch',direction)
                return
            key='@zoom_in' if direction>0 else '@zoom_out'
            self._down('key',key)
            self._wait(.04)
        self._action(move)

    def aim_step(self, dx, dy):
        if not all(isinstance(v, int) and -80 <= v <= 80 for v in (dx, dy)):
            raise ValueError('aim step must be an integer within +/-80')
        self._action(lambda: self._send_active('move_relative', dx, dy))

    def close_window_shortcut(self):
        def perform():
            self._down('key', 'alt')
            self._wait(.08)
            self._down('key', 'f4')
            self._wait(.08)
        self._action(perform)

    def stop(self):
        self.cancel.set()  # active pulse checks every 10 ms and releases in finally
        self._drain_pulses()


class MenuCursorNotPressed(RuntimeError):
    """The menu pointer lost its position before any button transport."""


class MenuInput(BoundedInput):
    """Absolute menu controls only. Never retry a move or click after uncertain delivery."""

    def click(self, position, *, before_press=None, reserve_press=None):
        """A menu reservation belongs to a down attempt, not to a cursor move.

        reserve_press is called exclusively after the hover and final port guard.
        Its return value can revoke this exact reservation only while the transport
        has not yet been reached. A failed or partial send is never replayed.
        """
        if len(position)!=2 or any(type(v) is not int for v in position):
            raise ValueError('integer menu position required')
        position=tuple(position)

        # Only explicit cursor samples before transport prove non-delivery.
        # If a queue receipt was written it must be revoked successfully
        # before reporting this to a caller which can re-observe the screen.
        missed = None
        def perform():
            nonlocal missed
            self._send_active('move_absolute',*position)
            deadline=self.clock()+.25
            while not self.backend.menu_cursor_matches(position):
                if self.clock()>=deadline:
                    missed='menu cursor did not arrive; no press issued'
                    return
                self._wait(.01)
            # No second move. Allow a transient guest pointer resync to settle
            # within the same bounded hover, never follow a moving pointer.
            hover_deadline = self.clock() + .25
            self._wait(.12)
            if reserve_press is not None:
                if not self.backend.menu_cursor_matches(position):
                    while self.clock() < hover_deadline:
                        self._wait(.01)
                        if self.backend.menu_cursor_matches(position):
                            self._wait(.025)
                            if self.backend.menu_cursor_matches(position):
                                break
                    else:
                        missed='menu cursor moved before press; no press issued'
                        return
            if before_press is not None:before_press()

            if reserve_press is None:
                self.check()
                if not self.backend.menu_cursor_matches(position):
                    missed='menu cursor moved before press; no press issued'
                    return
                self._down('mouse','left')
            else:
                self.check()
                if not self.backend.menu_cursor_matches(position):
                    missed='menu cursor moved before press; no press issued'
                    return
                revoke = reserve_press()
                try:
                    # File I/O may have delayed us. Fail closed if the client,
                    # user, point or dock changed while writing the receipt.
                    if before_press is not None:before_press()
                    self.check()
                    settled=self.backend.menu_cursor_matches(position)
                except BaseException:
                    revoke()
                    raise
                if not settled:
                    revoke()
                    missed='menu cursor moved before press; no press issued'
                    return
                # From here on, an exception cannot establish non-delivery.
                self._send_active('mouse_down','left')
            self._wait(.08)

        self._action(perform)
        if missed:
            raise MenuCursorNotPressed(missed)
