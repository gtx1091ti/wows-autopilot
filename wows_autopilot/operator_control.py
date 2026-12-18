"""In-battle operator control: takeover indicator and toggle hotkey (user 2026-12-13).

The indicator copies the client's own secondary-battery-off indicator (gui/unbound2/pc/battle/
weapons_panel/atba_indicator.unbound): a 60 px weapon-panel element with the icon on top and its
hotkey below, placed to the left of that indicator with the panel's 15 px group margin, so the
client's own P indicator keeps its slot. It shows while automatic takeover is active:
  appear  0.35 s  icon Easing.elastic_out  {alpha 0, scale 2} -> {alpha 1, scale 1}; hotkey quad_out fade
  vanish  0.50 s  icon Easing.elastic_in   {alpha 1, scale 1} -> {alpha 0, scale 2}; hotkey elastic_in fade
The configured key (default Insert), or a click on the visible icon, toggles between automatic and manual control.

Display only: a per-pixel-alpha layered window that never activates (WS_EX_NOACTIVATE,
MA_NOACTIVATE), sends no game input, and on any failure leaves the hotkey working without
stopping the battle runner. While the operator holds manual control the runner keeps observing
and recording but sends nothing.
"""
import ctypes as C
from contextlib import contextmanager
import math
import threading
import time
from ctypes import wintypes as W
from pathlib import Path

from .operator_keys import Binding, DEFAULT_VK, cap, name
from .viewport_contract import validate_stage_client_mapping

TOGGLE_VK = DEFAULT_VK
TOGGLE_KEY_NAME = name(DEFAULT_VK)
HOTKEY_LABEL = cap(DEFAULT_VK)
ART = Path(__file__).resolve().parents[1]/'assets/ui/13699633/gui/operator'

# Client HUD geometry in 1920x1080 client pixels. Unbound constants: SLOT_SIZE 60,
# PANEL_GROUP_MARGIN 15, SLOT_ATBA_ICON_WIDTH 26, HOTKEY_SIZE[MEDIUM] 20. The panel's left edge
# and slot bottom were measured on the live client (key boxes 1053..1071, slot 1 from x 704).
REFERENCE_HEIGHT = 1080
PANEL_LEFT, SLOT_BOTTOM, SLOT_SIZE = 704, 1052, 60
GROUP_MARGIN, ATBA_WIDTH, HOTKEY_SIZE = 15, 26, 20
SHOW_SECONDS, HIDE_SECONDS = .35, .5
CANVAS = (96, 190)

GWL_EXSTYLE = -20
WS_POPUP = 0x80000000
WS_EX_TOPMOST, WS_EX_TOOLWINDOW, WS_EX_LAYERED, WS_EX_NOACTIVATE = 0x8, 0x80, 0x80000, 0x08000000
WM_DESTROY, WM_LBUTTONDOWN, WM_MOUSEACTIVATE = 0x2, 0x201, 0x21
MA_NOACTIVATE = 3
SW_HIDE, SW_SHOWNOACTIVATE = 0, 4
ULW_ALPHA, AC_SRC_ALPHA = 2, 1
LRESULT = C.c_ssize_t
WNDPROC = C.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


def elastic_out(t):
    if t <= 0 or t >= 1:
        return min(max(t, 0), 1)
    return 2**(-10*t)*math.sin((t-.075)*2*math.pi/.3)+1


def elastic_in(t):
    if t <= 0 or t >= 1:
        return min(max(t, 0), 1)
    return -(2**(10*(t-1))*math.sin((t-1-.075)*2*math.pi/.3))


def quad_out(t):
    t = min(max(t, 0), 1)
    return 1-(1-t)**2


def indicator_state(visible, since, now):
    """Icon alpha/scale and hotkey alpha of the client's appear/vanish animation."""
    if visible:
        t = (now-since)/SHOW_SECONDS
        e = elastic_out(t)
        return {'alpha': min(max(e, 0), 1), 'scale': 2-e, 'hotkey_alpha': quad_out(t), 'settled': t >= 1}
    t = (now-since)/HIDE_SECONDS
    e = elastic_in(t)
    return {'alpha': min(max(1-e, 0), 1), 'scale': 1+e, 'hotkey_alpha': min(max(1-e, 0), 1), 'settled': t >= 1}


def hud_layout(frame, binding):
    """Compute native panel geometry from this ship's visible slot groups."""
    mapping=validate_stage_client_mapping(frame,binding)
    groups=frame['components']['global']
    weapons={r['data']['type'] for r in groups.get('weapon',[]) if 'type' in r.get('data',{})}
    slots={r['data']['index'] for r in groups.get('battleConsumable',[])
           if r.get('data',{}).get('ownerSquadronId')==-1 and type(r['data'].get('index')) is int}
    if not weapons.issubset({0,2,12}) or 0 not in weapons or not slots or len(slots)>6:
        return None
    # In this roster artillery has two ammunition icons. The angle selector
    # adds 28+3 UI units, while the optional F slot has a separate group gap.
    has_meter=bool((frame.get('own_ship') or {}).get('combat_instruction'))
    tail=GROUP_MARGIN if mapping['stage_height_ui']>=900 else 5
    panel=(1+len(weapons))*SLOT_SIZE+5+len(weapons)*tail
    panel+=len(slots)*SLOT_SIZE+(len(slots)-1)*5
    if 2 in weapons:panel+=31
    if has_meter:panel+=SLOT_SIZE+GROUP_MARGIN
    return layout(binding.height,binding.width,stage_scale=mapping['ui_to_client_scale'],
                  panel_width=panel)


def layout(client_height,client_width=None,*,stage_scale=None,panel_width=None):
    """Client-pixel rectangles of the icon slot and its hotkey (to the left of the P indicator)."""
    if stage_scale is not None and client_width is not None and panel_width is not None:
        # The native panel is bottom-centred, with 8+20 UI units below
        # its icon row. Do not apply Windows DPI scaling a second time.
        k=stage_scale
        left=round((client_width-panel_width*k)/2)
        bottom=client_height-28*k
        return dict(scale=k,client_width=client_width,client_height=client_height,
                    panel_width_ui=panel_width,panel_left=left,
                    icon_right=max(50*k,left-(ATBA_WIDTH+2*GROUP_MARGIN)*k),
                    slot_top=bottom-SLOT_SIZE*k,slot_bottom=bottom)
    # Legacy callers without stage data have only the original measurement.
    k = client_height/REFERENCE_HEIGHT
    icon_right = PANEL_LEFT-ATBA_WIDTH-GROUP_MARGIN-GROUP_MARGIN
    # The toolbar is anchored to the horizontal centre, not to the left edge.
    offset=0 if client_width is None else (client_width-1920*k)/2
    return {'scale': k, 'icon_right': max(50*k,icon_right*k+offset), 'slot_top': (SLOT_BOTTOM-SLOT_SIZE)*k,
            'slot_bottom': SLOT_BOTTOM*k}


class _Art:
    def __init__(self):
        from PIL import Image, ImageFont
        self.Image = Image
        self.icon = Image.open(ART/'icon_auto_takeover.png').convert('RGBA')
        self.key_bg = Image.open(ART/'hotkey_background_white.png').convert('RGBA')
        self.font = ImageFont.truetype(str(ART/'Warhelios_Bold.ttf'), 14)
        self.set_key(DEFAULT_VK)

    def set_key(self, vk):
        self.hotkey = self._hotkey(cap(vk))

    def _hotkey(self, label):
        from PIL import ImageDraw
        Image = self.Image
        probe = ImageDraw.Draw(Image.new('L', (1, 1)))
        box = probe.textbbox((0, 0), label, font=self.font)
        width = max(19, box[2]-box[0]+10)
        bg, edge = self.key_bg, 4
        key = Image.new('RGBA', (width, bg.height), (0, 0, 0, 0))
        # 9-slice stretch of the client's 19x19 hotkey background.
        key.paste(bg.crop((0, 0, edge, bg.height)), (0, 0))
        key.paste(bg.crop((bg.width-edge, 0, bg.width, bg.height)), (width-edge, 0))
        middle = bg.crop((edge, 0, bg.width-edge, bg.height)).resize((width-2*edge, bg.height))
        key.paste(middle, (edge, 0))
        draw = ImageDraw.Draw(key)
        x = (width-(box[2]-box[0]))/2-box[0]
        y = (bg.height-(box[3]-box[1]))/2-box[1]
        draw.text((x, y), label, font=self.font, fill=(0, 0, 0, 255))
        return key

    def frame(self, state):
        """Canvas with the icon centred at (CANVAS[0]/2, 75) and its hotkey under the slot."""
        Image = self.Image
        canvas = Image.new('RGBA', CANVAS, (0, 0, 0, 0))
        cx, cy = CANVAS[0]/2, 75
        if state['alpha'] > 0:
            s = max(state['scale'], .05)
            icon = self.icon.resize((max(1, round(self.icon.width*s)), max(1, round(self.icon.height*s))),
                                    Image.BILINEAR)
            icon = _fade(icon, state['alpha'])
            canvas.alpha_composite(icon, (round(cx-icon.width/2), round(cy-icon.height/2)))
        if state['hotkey_alpha'] > 0:
            key = _fade(self.hotkey, state['hotkey_alpha'])
            canvas.alpha_composite(key, (round(cx-key.width/2), round(cy+SLOT_SIZE/2+1)))
        return canvas


def _fade(image, alpha):
    if alpha >= 1:
        return image
    copy = image.copy()
    copy.putalpha(copy.getchannel('A').point(lambda a: int(a*alpha)))
    return copy


def _user32():
    user = C.WinDLL('user32', use_last_error=True)
    user.GetAsyncKeyState.argtypes = [C.c_int]; user.GetAsyncKeyState.restype = C.c_short
    user.GetForegroundWindow.restype = W.HWND
    user.GetClientRect.argtypes = [W.HWND, C.POINTER(W.RECT)]
    user.ClientToScreen.argtypes = [W.HWND, C.POINTER(W.POINT)]
    user.IsIconic.argtypes = [W.HWND]
    user.IsWindow.argtypes = [W.HWND]
    return user


class BITMAPINFOHEADER(C.Structure):
    _fields_ = [('biSize', W.DWORD), ('biWidth', W.LONG), ('biHeight', W.LONG), ('biPlanes', W.WORD),
                ('biBitCount', W.WORD), ('biCompression', W.DWORD), ('biSizeImage', W.DWORD),
                ('biXPelsPerMeter', W.LONG), ('biYPelsPerMeter', W.LONG), ('biClrUsed', W.DWORD),
                ('biClrImportant', W.DWORD)]


class BLENDFUNCTION(C.Structure):
    _fields_ = [('BlendOp', C.c_ubyte), ('BlendFlags', C.c_ubyte), ('SourceConstantAlpha', C.c_ubyte),
                ('AlphaFormat', C.c_ubyte)]


class WNDCLASSEXW(C.Structure):
    _fields_ = [('cbSize', W.UINT), ('style', W.UINT), ('lpfnWndProc', WNDPROC), ('cbClsExtra', C.c_int),
                ('cbWndExtra', C.c_int), ('hInstance', W.HINSTANCE), ('hIcon', W.HICON), ('hCursor', W.HANDLE),
                ('hbrBackground', W.HBRUSH), ('lpszMenuName', W.LPCWSTR), ('lpszClassName', W.LPCWSTR),
                ('hIconSm', W.HICON)]


class _LayeredWindow:
    """A click-through-where-transparent, never-activating, topmost per-pixel-alpha window."""

    def __init__(self, on_click):
        self.user = C.WinDLL('user32', use_last_error=True)
        self.gdi = C.WinDLL('gdi32', use_last_error=True)
        kernel = C.WinDLL('kernel32', use_last_error=True)
        u, g = self.user, self.gdi
        u.DefWindowProcW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]; u.DefWindowProcW.restype = LRESULT
        u.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, C.c_int, C.c_int, C.c_int, C.c_int,
                                      W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID]
        u.CreateWindowExW.restype = W.HWND
        u.RegisterClassExW.argtypes = [C.POINTER(WNDCLASSEXW)]; u.RegisterClassExW.restype = W.ATOM
        u.UnregisterClassW.argtypes = [W.LPCWSTR, W.HINSTANCE]
        u.UpdateLayeredWindow.argtypes = [W.HWND, W.HDC, C.POINTER(W.POINT), C.POINTER(W.SIZE), W.HDC,
                                          C.POINTER(W.POINT), W.COLORREF, C.POINTER(BLENDFUNCTION), W.DWORD]
        u.GetDC.argtypes = [W.HWND]; u.GetDC.restype = W.HDC
        u.ReleaseDC.argtypes = [W.HWND, W.HDC]
        u.ShowWindow.argtypes = [W.HWND, C.c_int]
        u.DestroyWindow.argtypes = [W.HWND]
        u.PeekMessageW.argtypes = [C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT]
        u.TranslateMessage.argtypes = [C.POINTER(W.MSG)]
        u.DispatchMessageW.argtypes = [C.POINTER(W.MSG)]
        g.CreateCompatibleDC.argtypes = [W.HDC]; g.CreateCompatibleDC.restype = W.HDC
        g.CreateDIBSection.argtypes = [W.HDC, C.c_void_p, W.UINT, C.POINTER(C.c_void_p), W.HANDLE, W.DWORD]
        g.CreateDIBSection.restype = W.HBITMAP
        g.SelectObject.argtypes = [W.HDC, W.HGDIOBJ]; g.SelectObject.restype = W.HGDIOBJ
        g.DeleteObject.argtypes = [W.HGDIOBJ]
        g.DeleteDC.argtypes = [W.HDC]
        kernel.GetModuleHandleW.restype = W.HMODULE
        self.instance = kernel.GetModuleHandleW(None)
        self.on_click = on_click

        def procedure(hwnd, message, wparam, lparam):
            if message == WM_MOUSEACTIVATE:
                return MA_NOACTIVATE
            if message == WM_LBUTTONDOWN:
                try:
                    self.on_click()
                except Exception:
                    pass
                return 0
            return u.DefWindowProcW(hwnd, message, wparam, lparam)

        self._procedure = WNDPROC(procedure)
        self.class_name = 'WowsAutopilotTakeoverIndicator%d' % id(self)
        cls = WNDCLASSEXW(cbSize=C.sizeof(WNDCLASSEXW), lpfnWndProc=self._procedure, hInstance=self.instance,
                          lpszClassName=self.class_name)
        if not u.RegisterClassExW(C.byref(cls)):
            raise OSError('RegisterClassExW failed')
        self.hwnd = u.CreateWindowExW(WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
                                      self.class_name, 'takeover', WS_POPUP, 0, 0, CANVAS[0], CANVAS[1],
                                      None, None, self.instance, None)
        if not self.hwnd:
            raise OSError('CreateWindowExW failed')
        self.shown = False

    def pump(self):
        message = W.MSG()
        while self.user.PeekMessageW(C.byref(message), None, 0, 0, 1):
            self.user.TranslateMessage(C.byref(message))
            self.user.DispatchMessageW(C.byref(message))

    def show(self, visible):
        if visible != self.shown:
            self.user.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE if visible else SW_HIDE)
            self.shown = visible

    def draw(self, image, x, y):
        width, height = image.size
        header = BITMAPINFOHEADER(biSize=C.sizeof(BITMAPINFOHEADER), biWidth=width, biHeight=-height,
                                  biPlanes=1, biBitCount=32, biCompression=0)
        screen = self.user.GetDC(None)
        memory = self.gdi.CreateCompatibleDC(screen)
        bits = C.c_void_p()
        bitmap = self.gdi.CreateDIBSection(screen, C.byref(header), 0, C.byref(bits), None, 0)
        try:
            data = _bgra(image)
            C.memmove(bits, data, len(data))
            old = self.gdi.SelectObject(memory, bitmap)
            blend = BLENDFUNCTION(0, 0, 255, AC_SRC_ALPHA)
            self.user.UpdateLayeredWindow(self.hwnd, screen, C.byref(W.POINT(int(x), int(y))),
                                          C.byref(W.SIZE(width, height)), memory, C.byref(W.POINT(0, 0)), 0,
                                          C.byref(blend), ULW_ALPHA)
            self.gdi.SelectObject(memory, old)
        finally:
            self.gdi.DeleteObject(bitmap)
            self.gdi.DeleteDC(memory)
            self.user.ReleaseDC(None, screen)

    def close(self):
        try:
            self.user.DestroyWindow(self.hwnd)
            self.pump()
        finally:
            self.user.UnregisterClassW(self.class_name, self.instance)


def _bgra(image):
    from PIL import Image, ImageChops
    r, g, b, a = image.split()
    r, g, b = (ImageChops.multiply(ch, a) for ch in (r, g, b))
    return Image.merge('RGBA', (b, g, r, a)).tobytes()


class OperatorControl:
    """Thread-safe auto/manual state, toggled by the hotkey or a click on the visible indicator."""

    def __init__(self, game_hwnd, *, user=None, show_badge=True, toggle_vk=TOGGLE_VK, binding_path=None, clock=time.monotonic):
        self.game_hwnd = int(game_hwnd) if game_hwnd else None
        self.user = user if user is not None else _user32()
        self.show_badge, self.clock = show_badge, clock
        self.binding = Binding(binding_path, toggle_vk, clock)
        self._lock = threading.Lock()
        self._manual = False
        self._manual_epoch = 0
        self._badge_hwnd = None
        self._hud_layout = None
        self._layout_source = None
        self._icon_visible = False
        self.history = []
        self.badge_state = 'not_started'
        self._stop = threading.Event()
        self._thread = None

    @property
    def manual(self):
        with self._lock:
            return self._manual

    def observe_hud(self, frame, binding):
        """Only touch the overlay. A bad or incomplete UI frame cannot block the controller."""
        try:
            key=(frame.get('session'),frame.get('battle_serial'),frame.get('sequence'),
                 binding.width,binding.height)
            if key==self._layout_source:return
            geometry=hud_layout(frame,binding)
            if geometry is not None:
                self._hud_layout=geometry
                self._layout_source=key
        except (AttributeError,KeyError,TypeError,ValueError,OverflowError):
            return

    def toggle(self, source):
        with self._lock:
            self._manual = not self._manual
            if self._manual:
                self._manual_epoch += 1
            self.history.append({'manual': self._manual, 'source': source, 'at': self.clock(),
                                 'toggle_key': name(self.toggle_vk)})
            return self._manual

    def ownership(self):
        with self._lock:
            return self._manual, self._manual_epoch

    @contextmanager
    def automatic_permit(self, epoch):
        """Serialize one native event with a change of owner. Never span a dwell."""
        with self._lock:
            yield not self._manual and epoch == self._manual_epoch

    def _click(self):
        # Like the client's own indicator, only the visible icon is clickable.
        if self._icon_visible:
            self.toggle('badge_click')

    def _foreground_ok(self):
        foreground = self.user.GetForegroundWindow()
        foreground = int(foreground) if foreground else 0
        return foreground in {h for h in (self.game_hwnd, self._badge_hwnd) if h}

    @property
    def toggle_vk(self):
        return self.binding.vk

    def poll_hotkey(self):
        """Edge-triggered toggle; ignored while another application has the foreground."""
        if self.binding.pressed(self.user) and self._foreground_ok():
            self.toggle('hotkey')
            return True
        return False

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name='operator-control', daemon=True)
            self._thread.start()
        return self

    def close(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)

    def _run(self):
        if self.show_badge and not (self.game_hwnd and self.user.IsWindow(self.game_hwnd)):
            self.badge_state = 'no_game_window'
        elif self.show_badge:
            try:
                self._run_indicator()
                return
            except Exception as error:  # display only: fall back to the hotkey alone
                self.badge_state = 'failed: ' + type(error).__name__ + ': ' + str(error)[:80]
        while not self._stop.is_set():
            try:
                self.poll_hotkey()
            except Exception:
                pass
            self._stop.wait(.03)

    def _run_indicator(self):
        try:
            C.windll.user32.SetThreadDpiAwarenessContext(C.c_void_p(-4))
        except Exception:
            pass
        art = _Art()
        rendered_vk = DEFAULT_VK
        window = _LayeredWindow(self._click)
        self._badge_hwnd = int(window.hwnd)
        self.badge_state = 'shown'
        visible, since = None, self.clock()
        last = None
        try:
            while not self._stop.is_set():
                window.pump()
                try:
                    self.poll_hotkey()
                except Exception:
                    pass
                if rendered_vk != self.toggle_vk:
                    rendered_vk = self.toggle_vk
                    art.set_key(rendered_vk)
                    last = None
                target = not self.manual
                if target != visible:
                    # Like the client's action="killAll": a toggle restarts the animation from its start.
                    visible, since = target, self.clock()
                state = indicator_state(visible, since, self.clock())
                self._icon_visible = visible and state['alpha'] > .5
                on_screen = (not self.user.IsIconic(self.game_hwnd)) and self._foreground_ok()
                window.show(on_screen)
                if on_screen:
                    rect, origin = W.RECT(), W.POINT(0, 0)
                    self.user.GetClientRect(self.game_hwnd, C.byref(rect))
                    self.user.ClientToScreen(self.game_hwnd, C.byref(origin))
                    geometry = self._hud_layout
                    if geometry is None:
                        geometry = layout(rect.bottom-rect.top, rect.right-rect.left)
                    elif (geometry['client_width'],geometry['client_height'])!=(rect.right-rect.left,rect.bottom-rect.top):
                        window.show(False)
                        self._stop.wait(.03)
                        last=None
                        continue
                    key = (round(state['alpha'], 3), round(state['scale'], 3), round(state['hotkey_alpha'], 3),
                           origin.x, origin.y, rect.right, rect.bottom, geometry)
                    if key != last:
                        frame = art.frame(state)
                        k = geometry['scale']
                        if (round(frame.width*k), round(frame.height*k)) != frame.size:
                            frame = frame.resize((round(frame.width*k), round(frame.height*k)), art.Image.BILINEAR)
                        icon_w = art.icon.width*k
                        centre_x = origin.x+geometry['icon_right']-icon_w/2
                        centre_y = origin.y+(geometry['slot_top']+geometry['slot_bottom'])/2
                        window.draw(frame, centre_x-frame.width/2, centre_y-75*k)
                        last = key
                self._stop.wait(.012 if not state['settled'] else .03)
        finally:
            window.close()

    def receipt(self):
        with self._lock:
            return {'manual': self._manual, 'toggles': list(self.history), 'badge': self.badge_state,
                    'hud_layout': self._hud_layout,
                    'toggle_key': name(self.toggle_vk)}
