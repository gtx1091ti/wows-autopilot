"""Supervise only local child processes while solver holds the installation lock."""
import ctypes as C
import json
import subprocess
import time
from .error_log import startup, record

RETRY = (2, 5, 10, 30, 60)


def own_children():
    """Windows closes the private job on process death, even for native crashes.
    Assign ourselves before spawning any worker. Never attach the game process.
    """
    from ctypes import wintypes as W
    class Limits(C.Structure):
        _fields_ = [('per_process', C.c_int64), ('per_job', C.c_int64),
                    ('flags', W.DWORD), ('min_ws', C.c_size_t), ('max_ws', C.c_size_t),
                    ('active', W.DWORD), ('affinity', C.c_size_t),
                    ('priority', W.DWORD), ('schedule', W.DWORD)]

    class Extended(C.Structure):
        _fields_ = [('basic', Limits), ('io', C.c_uint64 * 6), ('memory', C.c_size_t * 4)]

    api = C.WinDLL('kernel32', use_last_error=True)
    api.CreateJobObjectW.restype = W.HANDLE
    api.SetInformationJobObject.argtypes = [W.HANDLE, C.c_int, C.c_void_p, W.DWORD]
    api.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
    job = api.CreateJobObjectW(None, None)
    limits = Extended()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not job or not api.SetInformationJobObject(job, 9, C.byref(limits), C.sizeof(limits)) or not api.AssignProcessToJobObject(job, -1):
        raise C.WinError(C.get_last_error())
    # Raw, non-inheritable handle intentionally held until process termination.
    return job


class Worker:
    def __init__(self, name, command):
        self.name, self.command = name, command
        self.process = None
        self.due = self.failures = 0

    def tick(self, root, now, flags):
        if self.process is not None:
            code = self.process.poll()
            if code is None:
                return True
            self.process = None
            if self.name == 'daemon' and code == 0:
                return False  # installer shutdown
            if now - self.started >= 60:
                self.failures = 0
            reason = str(code)
        elif now < self.due:
            return True
        else:
            try:
                self.process = subprocess.Popen(self.command, cwd=root, creationflags=flags)
            except OSError as error:
                reason = repr(error)
            else:
                self.started = now
                startup(root, 'worker_started', worker=self.name, child=self.process.pid)
                return True
        delay = RETRY[min(self.failures, len(RETRY)-1)]
        self.failures += 1
        self.due = now + delay
        startup(root, 'worker_retry', worker=self.name, reason=reason, seconds=delay)
        if self.name == 'daemon':
            record(root, 'daemon_exit', reason, source=root/'output/portable-service.log')
        return True

    def stop(self):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            self.process.wait()


def supervise(root, daemon, board, flags):
    duty, dashboard = Worker('daemon', daemon), Worker('board', board)
    pulse = root/'output/service-pulse.json'
    try:
        while duty.tick(root, time.monotonic(), flags):
            now = time.monotonic()
            dashboard.tick(root, now, flags)
            if duty.process and now - duty.started > 45:
                try:
                    beat = json.loads(pulse.read_bytes())
                    stale = (beat.get('pid') == duty.process.pid and
                             beat.get('idle') is True and duty.started <= beat['mono'] < now - 45)
                except (OSError, ValueError, TypeError, KeyError, AttributeError):
                    stale = False
                if stale:
                    # Never forcibly recycle an input owner in a live game.
                    try:
                        processes = subprocess.check_output(['tasklist','/fo','csv'], timeout=5,
                                                            creationflags=flags)
                    except (OSError, subprocess.SubprocessError):
                        time.sleep(5)
                        continue
                    if b'worldofwarships64.exe' in processes.lower():
                        time.sleep(5)
                        continue
                    startup(root, 'idle_worker_stalled', child=duty.process.pid)
                    duty.stop()
            time.sleep(1)
    finally:
        duty.stop()
        dashboard.stop()
