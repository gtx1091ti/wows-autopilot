"""Keep Windows game controls local to the calling interactive session."""
import csv
import ctypes
import os
from functools import lru_cache


@lru_cache(maxsize=1)
def _kernel():
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.ProcessIdToSessionId.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)]
    kernel.ProcessIdToSessionId.restype = ctypes.c_int
    kernel.WTSGetActiveConsoleSessionId.restype = ctypes.c_uint32
    return kernel


def session_of(pid):
    session = ctypes.c_uint32()
    if not _kernel().ProcessIdToSessionId(pid, ctypes.byref(session)):
        return None
    return session.value


def local_process(pid):
    current = session_of(os.getpid())
    return current not in (None, 0, 0xffffffff) and session_of(pid) == current


def console_session():
    current = session_of(os.getpid())
    return current not in (None, 0, 0xffffffff) and current == _kernel().WTSGetActiveConsoleSessionId()


def local_game_running(process_list):
    """Game Center can forward a launch request to an existing instance."""
    own_session = session_of(os.getpid())
    if own_session in (None, 0, 0xffffffff):
        raise RuntimeError('cannot verify the interactive Windows session')
    running = False
    for row in csv.reader(process_list.splitlines()):
        if not row:
            continue
        name = row[0].casefold()
        if name not in ('worldofwarships64.exe', 'wgc.exe'):
            continue
        if len(row) < 4 or not row[3].isascii() or not row[3].isdecimal():
            raise RuntimeError('game process session is unavailable')
        if int(row[3]) != own_session:
            raise RuntimeError(f'{name} belongs to another Windows session')
        if name == 'worldofwarships64.exe':
            running = True
    return running
