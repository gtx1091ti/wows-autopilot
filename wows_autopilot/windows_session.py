"""Keep Windows game controls local to the calling interactive session."""
import csv
import ctypes
import json
import os
from functools import lru_cache


@lru_cache(maxsize=1)
def _kernel():
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.ProcessIdToSessionId.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)]
    kernel.ProcessIdToSessionId.restype = ctypes.c_int
    kernel.WTSGetActiveConsoleSessionId.restype = ctypes.c_uint32
    kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.GetProcessTimes.argtypes = [ctypes.c_void_p] + [ctypes.POINTER(ctypes.c_uint64)] * 4
    kernel.GetProcessTimes.restype = ctypes.c_int
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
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


def local_game_pid(process_list):
    """Check the whole list before returning an ID. WGC can forward across sessions."""
    own_session = session_of(os.getpid())
    if own_session in (None, 0, 0xffffffff):
        raise RuntimeError('cannot verify the interactive Windows session')
    client = None
    for row in csv.reader(process_list.splitlines()):
        if not row:
            continue
        name = row[0].casefold()
        if name not in ('worldofwarships64.exe', 'worldofwarships.exe', 'wgc.exe', 'wgc_api.exe'):
            continue
        if len(row) < 4 or not row[3].isascii() or not row[3].isdecimal():
            raise RuntimeError('game process session is unavailable')
        if int(row[3]) != own_session:
            raise RuntimeError(f'{name} belongs to another Windows session')
        if name == 'worldofwarships64.exe':
            if not row[1].isascii() or not row[1].isdecimal() or int(row[1]) <= 0:
                raise RuntimeError('game PID is unavailable')
            if client is not None and client != int(row[1]):
                raise RuntimeError('multiple local clients would share the same port files')
            client = int(row[1])
    return client


def local_game_running(process_list):
    return local_game_pid(process_list) is not None


def current_json(path, started_ns):
    """Ignore shared mod files written before the current client was created."""
    with path.open('rb') as stream:
        if os.fstat(stream.fileno()).st_mtime_ns < started_ns:
            raise ValueError('status predates this client')
        value = json.load(stream)
    if not isinstance(value, dict):
        raise ValueError('invalid client status')
    return value


def process_start_ns(pid):
    """Creation time on the same UTC clock as NTFS timestamps, or None on exit."""
    kernel = _kernel()
    stamp = ctypes.c_uint64
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        created, exited, system, user = stamp(), stamp(), stamp(), stamp()
        if not kernel.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                      ctypes.byref(system), ctypes.byref(user)) or exited.value:
            return None
        return (created.value - 116444736000000000) * 100
    finally:
        kernel.CloseHandle(handle)
