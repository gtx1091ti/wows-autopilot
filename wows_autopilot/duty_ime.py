"""Per-duty, foreground-only Chinese input method recovery.

The battle and return workers ask only after missing actual game receipts.
No layout switch, simulated shortcuts, keyboard contents or profile changes.
The resident owner can undo a change even after the worker has exited.
"""
import ctypes as C
import mmap
import os
import re
import struct
import time
from typing import NamedTuple


ENV = 'WOWS_DUTY_IME'
_STATE = struct.Struct('<QIIQQI?I')
_TAG = b'IME1'
_NATIVE = 1  # IME_CMODE_NATIVE


class State(NamedTuple):
    hwnd: int
    pid: int
    tid: int
    layout: int
    ime: int
    conversion: int
    opened: bool


class GameIME:
    """Read only a game thread's own IME. Never address the game with a message."""
    def __init__(self, hwnd, pid):
        from .windows_input import GUITHREADINFO, DWORD
        user=C.WinDLL('user32',use_last_error=True)
        imm=C.WinDLL('imm32',use_last_error=True)
        self.hwnd,self.pid=hwnd,pid
        ptr=C.c_void_p
        def api(dll,key,out,*args):
            fun=getattr(dll,key)
            fun.argtypes=args
            fun.restype=out
            return fun
        self.foreground=api(user,'GetForegroundWindow',ptr)
        self.thread=api(user,'GetWindowThreadProcessId',DWORD,ptr,C.POINTER(DWORD))
        self.gui=api(user,'GetGUIThreadInfo',C.c_int,DWORD,C.POINTER(GUITHREADINFO))
        self.layout=api(user,'GetKeyboardLayout',ptr,DWORD)
        self.default=api(imm,'ImmGetDefaultIMEWnd',ptr,ptr)
        self.control=api(user,'SendMessageTimeoutW',C.c_ssize_t,ptr,C.c_uint,C.c_size_t,
                         C.c_ssize_t,C.c_uint,C.c_uint,C.POINTER(C.c_size_t))

    def identity(self):
        from .windows_input import GUITHREADINFO, DWORD
        if not self.hwnd or not self.pid or self.foreground()!=self.hwnd:return None
        pid=DWORD()
        tid=self.thread(self.hwnd,C.byref(pid))
        if not tid or pid.value!=self.pid:return None
        info=GUITHREADINFO()
        info.cbSize=C.sizeof(info)
        if (not self.gui(tid,C.byref(info)) or info.hwndActive!=self.hwnd
                or info.hwndFocus!=self.hwnd or info.hwndMenuOwner or info.hwndCaret
                or info.hwndMoveSize):
            return None
        layout=self.layout(tid)
        if not layout or (layout & 0x3ff)!=4:return None  # LANG_CHINESE
        ime=self.default(self.hwnd)
        if (not ime or ime==self.hwnd or self.thread(ime,C.byref(pid))!=tid
                or pid.value!=self.pid or self.foreground()!=self.hwnd):
            return None
        return self.hwnd,self.pid,tid,layout,ime

    def _message(self,ime,command,value=0):
        # WM_IME_CONTROL on ImmGetDefaultIMEWnd. Bound each wait, abort if
        # the recipient hangs or is destroyed. A timeout is never "closed".
        result=C.c_size_t()
        if not self.control(ime,0x0283,command,value,0x23,80,C.byref(result)):
            return None
        return result.value

    def read(self):
        key=self.identity()
        if key is None:return None
        opened=self._message(key[-1],5)  # IMC_GETOPENSTATUS
        mode=self._message(key[-1],1)    # IMC_GETCONVERSIONMODE
        if opened not in (0,1) or mode is None or mode>0xffff or self.identity()!=key:return None
        return State(*key,mode,bool(opened))

    def set_open(self,prior,opened):
        if self.read()!=prior or self.identity()!=prior[:5]:return None
        self._message(prior.ime,6,int(opened))  # IMC_SETOPENSTATUS
        # The first reply may be (closed, 0x401) while the next UI tick
        # reopens the very same IME in alphanumeric mode (open, 0).
        # Save the settled fingerprint only on this rare recovery path.
        previous=None
        for delay in (0.,.035,.045,.06):
            if delay:time.sleep(delay)
            after=self.read()
            if not after or after[:5]!=prior[:5]:return None
            if opened:
                if after.opened:return after
            else:
                if after.conversion not in (prior.conversion,0):return None
                if after==previous and (not after.opened or after.conversion==0):
                    return after
            previous=after
        return None

    def restore_conversion(self,current,mode):
        # Only undo our own verified change on the same foreground thread.
        # Do not open a text field or send shortcuts to create an IME context.
        if (not current.opened or current.conversion!=0 or not mode & _NATIVE
                or self.read()!=current or self.identity()!=current[:5]):
            return False
        self._message(current.ime,2,mode)  # IMC_SETCONVERSIONMODE
        return self.read()==current._replace(conversion=mode)


class ImeLease:
    """Remember only the settled game IME fingerprint and original mode."""
    def __init__(self,name,data):
        self.name,self.data=name,data

    @staticmethod
    def _open(name):
        return mmap.mmap(-1,8+_STATE.size,tagname='Local\\WoWSAutopilot-ime-'+name)

    @classmethod
    def create(cls):
        name=os.urandom(16).hex()
        data=cls._open(name)
        data[:4]=_TAG
        return cls(name,data)

    def suspend(self,device):
        if self.data[4]:return 'already_checked'
        prior=device.read()
        if not prior:return 'unknown'
        if not prior.opened or not prior.conversion & _NATIVE:return 'already_closed'
        if self.data[4]:return 'already_checked'
        self.data[4]=1
        try:
            closed=device.set_open(prior,False)
            if not closed:return 'unconfirmed'
            _STATE.pack_into(self.data,8,*closed,prior.conversion)
            self.data[4]=2
            return 'closed'
        finally:
            if self.data[4]==1:self.data[4]=3

    def restore(self,window,make=GameIME):
        # Never reactivate a different window or an input method the user
        # changed while the task was running.
        until=time.monotonic()+.55
        while self.data[4]==1 and time.monotonic()<until:time.sleep(.01)
        if self.data[4]!=2:return None
        self.data[4]=3
        *fields,mode=_STATE.unpack_from(self.data,8)
        closed=State(*fields)
        if window!=(closed.hwnd,closed.pid):return 'owner_changed'
        device=make(*window)
        if device.read()!=closed:return 'state_changed'
        opened=closed if closed.opened else device.set_open(closed,True)
        if not opened:return 'restore_unconfirmed'
        if opened.conversion==mode:return 'restored'
        return 'restored' if device.restore_conversion(opened,mode) else 'restore_unconfirmed'

    def close(self):
        self.data.close()


def recover_after_missed_input(binding):
    name=os.environ.get(ENV)
    if os.environ.get('WOWS_AUTO_TASK')!='1' or not name or not re.fullmatch('[0-9a-f]{32}',name):
        return 'not_owned'
    try:
        with ImeLease._open(name) as data:
            if data[:4]!=_TAG:return 'not_owned'
            return ImeLease(name,data).suspend(GameIME(binding.hwnd,binding.pid))
    except (OSError,ValueError,AttributeError):
        return 'unavailable'
