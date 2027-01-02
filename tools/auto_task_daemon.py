"""Guest auto-task daemon driven by the port "自动任务" window (feedback.md 40).

The AutoTask mod mirrors the window's saved settings and its start/stop tokens into
PnFMods/AutoTask/auto-task.json; this daemon writes its status back to auto-task-daemon.json
for the port button and window. A task runs the finite, ordered plan saved at the start of this run:

* in port: ``run_asymmetric_battle --next-battle --auto-queue``; a battle found already running:
  ``--take-over`` (at most 3 attempts per battle);
* after a normal battle, a verified results window is dismissed before another
  dock submission. The spectator path may instead submit a verified direct
  continuation. Both paths require a new battle receipt before taking over.
* front-window guard (optional): while a task runs, the game window is kept foreground/focused;
* a submitted queue, loading, and active play share the takeover key. It
  toggles control and makes this the last match. Otherwise a key or operator
  click in the client stops the task. F12 stays the hard stop.
* "login start": a fresh client session starts a task by itself; "exit when done": the client is
  closed after the last battle;
* clean pipeline: after every controller run only the structured sandbox replay
  (battle-sandbox.jsonl.zst, verified to decode) is kept in its capture folder; runs that never
  entered a battle are removed entirely, as are our child logs and menu screenshots. The game's
  own files (including its replays) are never touched.

Runs in the interactive desktop session (logon task) and never exits on a step failure.
"""
import ctypes as C
from ctypes import wintypes as W
from datetime import datetime, timezone
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import subprocess
import sys
import threading
import traceback
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.runtime_paths import build_directory, game_executable, replay_directory
from wows_autopilot.sandbox_replay_codec import REPLAY_NAMES
from wows_autopilot.replay_finalizer import ReplayFinalizer
from wows_autopilot.operator_presence import OperatorInput, TaskStopKeys
from wows_autopilot.windows_input import (GUITHREADINFO, POINT, RECT,
    configure_thread_dpi_api, physical_client_coordinates)
from wows_autopilot.error_log import installed_version, record, startup
from wows_autopilot.continuation import Continuation, review_results, unposted_continuation
from wows_autopilot.port_flow import PortFlow
from wows_autopilot.duty_handoff import DutyHandoff, ENV as HANDOFF_ENV
from wows_autopilot.duty_ime import ImeLease, ENV as IME_ENV
from wows_autopilot.daily_containers import DailyCollection, selected_type
from wows_autopilot.duty_plan import freeze_plan, sailable, task_step, requires_switch, label as duty_label
from wows_autopilot.duty_course import Course, saved_cards
from wows_autopilot.windows_session import (console_session, current_json, local_game_pid,
                                           local_process, process_start_ns)

STATE = build_directory() / 'res_mods/PnFMods/AutoTask/auto-task.json'
CARD = STATE.with_name('auto-task-daemon.json')
STOP = ROOT / 'output/auto-task-stop.json'
STATUS = ROOT / 'output/auto-task-status.json'
WORK = ROOT / 'output/auto-task'
TRIALS = ROOT / 'evidence/telemetry/trials'
OBJECTS = ROOT / 'evidence/source-objects'
BINDING = ROOT / 'evidence/live-window.json'
PYTHON = ROOT / '.venv-runtime/Scripts/python.exe'
VISION = ROOT / '.venv/Scripts/python.exe'
REPLAY = REPLAY_NAMES[0]
CAPTURE = re.compile(r'asymmetric-battle-\d{8}T\d{6,}Z')
FRESH_SECONDS = 10.0
WINDOW_REVIEW_SECONDS = 3.0
GRACE_SECONDS = 20.0
LOGIN_WINDOW_SECONDS = 600.0
MAX_TAKEOVERS_PER_BATTLE = 3
ABSENT_SECONDS, UNKNOWN_SECONDS = 3.0, 20.0
DEAD_EXIT_SETTLE_SECONDS = 10.0
CONTINUE_WAIT_SECONDS = 600.0
FAILURE_BACKOFF = (15, 30, 60, 120, 300)
BATTLE_DONE = ('own_ship_destroyed', 'battle_inactive_outcome_unverified')
OUTSIDE_GRACE_SECONDS = 1.0  # the task-start click, and input from the last battle moment, are not interventions
INTERVENTION_RESULT = '已人工干预（局外操作），任务已停止，请重新开始'

user = C.WinDLL('user32', use_last_error=True)
kernel = C.WinDLL('kernel32', use_last_error=True)
user.GetForegroundWindow.restype = W.HWND
user.WindowFromPoint.argtypes = [POINT]
user.WindowFromPoint.restype = W.HWND
user.GetAncestor.argtypes = [W.HWND,W.UINT]
user.GetAncestor.restype = W.HWND
user.ScreenToClient.argtypes = [W.HWND,C.POINTER(POINT)]
user.GetClientRect.argtypes = [W.HWND,C.POINTER(RECT)]
user.GetGUIThreadInfo.argtypes = [W.DWORD,C.POINTER(GUITHREADINFO)]
user.IsChild.argtypes = [W.HWND,W.HWND]
configure_thread_dpi_api(user)
user.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
user.IsWindow.argtypes = user.IsWindowVisible.argtypes = user.IsIconic.argtypes = [W.HWND]
user.ShowWindow.argtypes = [W.HWND, C.c_int]
user.SetForegroundWindow.argtypes = user.BringWindowToTop.argtypes = user.SetFocus.argtypes = [W.HWND]
user.AttachThreadInput.argtypes = [W.DWORD, W.DWORD, W.BOOL]
user.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
user.GetAsyncKeyState.argtypes = [C.c_int]
user.GetAsyncKeyState.restype = C.c_short
EnumProc = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
user.EnumWindows.argtypes = [EnumProc, W.LPARAM]
kernel.OpenProcess.restype = W.HANDLE
kernel.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)]
kernel.CloseHandle.argtypes = [W.HANDLE]


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def read_json(path):
    try:
        return json.loads(Path(path).read_bytes())
    except (OSError, ValueError):
        return None


def write_json(path, value, *, ascii_only=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=ascii_only, indent=None if ascii_only else 2),
                         encoding='ascii' if ascii_only else 'utf-8')
    os.replace(temporary, path)


def process_path(pid):
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        size = W.DWORD(32768)
        buffer = C.create_unicode_buffer(size.value)
        return buffer.value if kernel.QueryFullProcessImageNameW(handle, 0, buffer, C.byref(size)) else None
    finally:
        kernel.CloseHandle(handle)


def game_window():
    """The visible top-level window of the selected client executable: (hwnd, pid) or None."""
    expected = PureWindowsPath(game_executable())
    found = []

    def visit(hwnd, _):
        if user.IsWindowVisible(hwnd):
            pid = W.DWORD()
            user.GetWindowThreadProcessId(hwnd, C.byref(pid))
            path = process_path(pid.value)
            if path and PureWindowsPath(path) == expected and local_process(pid.value):
                found.append((hwnd, pid.value))
        return True
    user.EnumWindows(EnumProc(visit), 0)
    return found[0] if found else None


def sole_client(pid):
    """Only one game may be producing events in the shared mod directory."""
    try:
        data = subprocess.check_output(
            ['tasklist', '/fi', 'IMAGENAME eq WorldOfWarships64.exe', '/fo', 'csv', '/nh'],
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=3)
        return local_game_pid(data.decode('mbcs', errors='replace')) == pid
    except (OSError, subprocess.SubprocessError, RuntimeError):
        return False


def bound_game_window(window):
    hwnd, expected_pid = window
    pid = W.DWORD()
    if not user.GetWindowThreadProcessId(hwnd, C.byref(pid)) or pid.value != expected_pid:
        return False
    if not local_process(expected_pid):
        return False
    path = process_path(expected_pid)
    return bool(path and PureWindowsPath(path) == PureWindowsPath(game_executable()))


def bring_to_front(hwnd, expected_pid=None):
    pid = W.DWORD()
    if not user.GetWindowThreadProcessId(hwnd, C.byref(pid)) or not local_process(pid.value):
        return False
    if expected_pid is not None and pid.value != expected_pid:
        return False
    if user.IsIconic(hwnd):
        user.ShowWindow(hwnd, 9)  # SW_RESTORE
    elif user.GetForegroundWindow() == hwnd:
        # A moved window can already be in front with no keyboard focus.
        # Leave the active menu, IME, in-progress move and child controls alone.
        gui=GUITHREADINFO()
        gui.cbSize=C.sizeof(gui)
        tid=user.GetWindowThreadProcessId(hwnd,None)
        if (not tid or not user.GetGUIThreadInfo(tid,C.byref(gui)) or
                gui.hwndMoveSize or gui.hwndMenuOwner or gui.hwndCaret or
                gui.hwndFocus==hwnd or (gui.hwndFocus and user.IsChild(hwnd,gui.hwndFocus))):
            return False
    foreground = user.GetForegroundWindow()
    mine = kernel.GetCurrentThreadId()
    other = user.GetWindowThreadProcessId(foreground, None) if foreground else 0
    target = user.GetWindowThreadProcessId(hwnd, None)
    attached = []
    for thread in {other, target} - {0, mine}:
        if user.AttachThreadInput(mine, thread, True):
            attached.append(thread)
    try:
        user.BringWindowToTop(hwnd)
        user.SetForegroundWindow(hwnd)
        user.SetFocus(hwnd)
    finally:
        for thread in attached:
            user.AttachThreadInput(mine, thread, False)
    return True


def replay_decodes(path):
    from wows_autopilot.sandbox_replay_codec import iter_frames
    count = 0
    for _ in iter_frames(path, with_tracks=False, strict=True):
        count += 1
    return count


def remove(entry):
    """Delete a file or tree; archive source snapshots are read-only hard links."""
    def writable(function, path, _):
        os.chmod(path, stat.S_IWRITE)
        function(path)
    if entry.is_dir() and not entry.is_symlink():
        shutil.rmtree(entry, onerror=writable)
    else:
        try:
            entry.unlink()
        except PermissionError:
            os.chmod(entry, stat.S_IWRITE)
            entry.unlink()


def prune_source_objects():
    """Drop content-addressed archive sources no capture links to any more (link count 1)."""
    removed = 0
    if not OBJECTS.is_dir():
        return removed
    for blob in OBJECTS.glob('*/*'):
        if blob.is_file() and (blob.name.endswith('.pending') or blob.stat().st_nlink <= 1):
            remove(blob)
            removed += 1
    for bucket in OBJECTS.iterdir():
        if bucket.is_dir() and not any(bucket.iterdir()):
            bucket.rmdir()
    return removed


def clean_capture(capture):
    """Keep only the verified structured replay of one capture launched by this daemon."""
    if not CAPTURE.fullmatch(capture or ''):
        return {'capture': capture, 'skipped': 'not an asymmetric capture id'}
    folder = (TRIALS / capture).resolve()
    if folder.parent != TRIALS.resolve() or not folder.is_dir():
        return {'capture': capture, 'skipped': 'no capture folder'}
    candidates = [folder/name for name in REPLAY_NAMES if (folder/name).is_file()]
    if len(candidates)>1:
        return {'capture':capture,'kept_everything':'ambiguous replay'}
    replay = candidates[0] if candidates else folder / REPLAY
    if replay.is_file():
        try:
            frames = replay_decodes(replay)
        except Exception as error:
            return {'capture': capture, 'kept_everything': 'replay does not decode: ' + repr(error)}
        if frames <= 0:
            return {'capture': capture, 'kept_everything': 'replay has no frames'}
        removed = 0
        for entry in folder.iterdir():
            if entry == replay:
                continue
            remove(entry)
            removed += 1
        return {'capture': capture, 'replay_frames': frames, 'removed_entries': removed}
    if (folder / 'port-queue-attempt.json').exists():
        # A reserved queue click whose outcome was never resolved guards against a double queue.
        return {'capture': capture, 'kept_everything': 'unresolved queue reservation'}
    remove(folder)
    return {'capture': capture, 'removed_folder': 'never produced a replay'}


class Daemon:
    def __init__(self):
        self.child = None
        self.child_kind = None
        self.child_log = None
        self.stop_sent = None
        self.task = None
        self.course = None
        self.collection = self.collection_port = None
        self.result = '未开始'
        self.start_problem = False
        self.request_id = ''
        self.start_status = {}
        self.binding_since = None
        self.run_seen = None
        self.halt_seen = None
        self.session = None
        self.client = None
        self.pending_start = None
        self.battle_key = None
        self.continuation = self.continuation_flow = None
        self.exit_origin = None
        self.takeovers = 0
        self.counted = set()
        self.failures = 0
        self.next_launch = 0.0
        self.dead_exit = None
        self.settle_until = 0.0
        self.closing = None
        self.events = []
        self.focus_restores = 0
        self.focus_attempts = 0
        self.last_status = None
        self.card_written = 0.0
        self.last_card = None
        self.archiver = ReplayFinalizer(replay_directory(),lambda name,error:
            record(ROOT,'replay_repack_failed',error,capture=name))
        self.stop_keys = TaskStopKeys(STATE)
        self.join = None
        self.last_play_state = None
        self.play_hwnd = None
        self.play_pid = None
        self.window_review_until=None
        self.outside_since = None
        self.task_started_at = 0.0
        threading.Thread(target=self.watch_stop_keys, daemon=True).start()
        try:
            self.operator = OperatorInput()
            self.operator.client_click = self.client_click
            self.operator.start()
        except Exception as error:  # Hotkeys remain available without a mouse hook.
            record(ROOT, 'operator_init', traceback.format_exc())
            self.operator = None
            self.operator_error = repr(error)
        else:
            self.operator_error = None

    # ---- bookkeeping -------------------------------------------------------------------------
    def trace(self, stage, **fields):
        startup(STATUS.parent.parent, stage, request=getattr(self,'request_id',''), **fields)

    def transition(self, key, value, **fields):
        seen=self.__dict__.setdefault('start_status',{})
        if seen.get(key)!=value:
            seen[key]=value
            self.trace(key, state=value, **fields)

    def reject_start(self, reason):
        if not self.pending_start:return
        origin=self.pending_start[1]
        self.pending_start=None
        if self.task is None:
            self.result='启动未完成：'+reason
            self.start_problem=True
        self.note('start_rejected',reason=reason,origin=origin)
        record(STATUS.parent.parent,'start_rejected',reason,request=getattr(self,'request_id',''))

    def pending(self, origin, state):
        self.request_id=f'{os.getpid()}-{time.time_ns()}'
        self.trace('start_received',origin=origin,entry=state.get('control_mode'),seq=state.get('seq'),
                   battle=state.get('battle_seq'),ready=state.get('prefs_ready'))
        self.pending_start=(time.monotonic()+1.,origin)
        if self.task is not None:self.reject_start('已有任务在运行')

    def note(self, kind, **fields):
        if kind in ('start_rejected','task_start','task_end','invalid_duty_plan','launch','run_exit',
                    'duty_step','battle_entered','client_evidence_lost','operator_intervention',
                    'continue_receipt','daemon_start','daemon_step_error','final_port_receipt','daily_containers',
                    'reentry_via_port','reentry_port_verified','window_review','window_restored',
                    'departure_unconfirmed','input_method','card_skipped'):
            safe={k:v for k,v in fields.items() if k in ('origin','completed','count','mode','ship_choice',
                'result','reason','code','run','completion','battle_seq','verified','input','box_type',
                'window_present','heartbeat_present','process_present')}
            self.trace(kind,**safe)
        event = dict(at=now_iso(), kind=kind, **fields)
        self.events = (self.events + [event])[-40:]
        print(json.dumps(event, ensure_ascii=False), flush=True)

    def queued_at(self,state):
        """An actual submission, scoped to the source session and serial.

        A worker exists before a click and after a battle. Neither of those
        intervals, nor a reserved but unposted click, counts as loading.
        """
        join=getattr(self,'join',None)
        if not join or not state or not self.task:return None
        if self.child_kind not in ('next_battle','dead_exit','results_exit') and not self.continuation:
            return None
        session,serial,handle=join
        if (state.get('session')!=session or session!=self.session or
                type(state.get('battle_seq')) is not int or state['battle_seq']!=serial):
            return None
        return handle.submitted

    def outside_play(self):
        # Read only on a takeover edge. The child named next_battle owns both
        # the queue and the match, so its name alone cannot decide the phase.
        if self.resting():
            # The player may use the computer meanwhile. Only the game's own window counts.
            return True if self.play_hwnd and user.GetForegroundWindow()==self.play_hwnd else None
        state=read_json(STATE)
        if (not isinstance(state,dict) or state.get('session')!=self.session
                or type(state.get('in_battle')) is not bool):
            state=self.last_play_state
        if self.queued_at(state) is not None:
            return False if self.play_hwnd and user.GetForegroundWindow()==self.play_hwnd else None
        if not state or state.get('session')!=self.session or state.get('in_battle') is not True:
            return True
        key=(self.session,state.get('battle_seq'))
        continuation=self.continuation
        if ((self.child_kind in ('dead_exit','final_port') and key==self.exit_origin)
                or self.dead_exit==key or (continuation is not None and continuation.key==key)):
            return True
        # The ship may already be sunk while its runner is sealing the
        # replay. AutoTask remains in_battle until the spectator leaves.
        try:
            flow=PortFlow.installed(STATE.parent.parent/'TelemetryProbe')
            current=flow.read(terminal=True) if flow else None
            if (current and current[0].get('battle_serial')==key[1]
                    and current[1].get('phase') in ('sunk','battle_ended')):
                return True
        except (OSError,RuntimeError,ValueError,TypeError,KeyError):
            pass
        if self.play_hwnd is not None and user.GetForegroundWindow()!=self.play_hwnd:
            return None  # A foreground editor's keypress is not a game takeover.
        return False

    def watch_stop_keys(self):
        while True:
            join=self.join
            self.stop_keys.poll(user,self.task is not None or self.pending_start is not None,self.outside_play,
                                battle_edge=join[2].toggle if join else None)
            time.sleep(.01 if join else .02)

    def consume_stop_key(self):
        key=self.stop_keys.consume()
        if not key:return
        self.await_login_prefs=False
        self.reject_start("用户按键停止")
        if key=='battle_toggle':
            if self.task is None:return
            self.task.setdefault('stop_key',self.stop_keys.key_name)
            self.stop_after_battle('hotkey')
            return
        result=('F12 硬急停：任务已停止' if key=='F12' else '已按 %s 停止自动任务，请重新开始' % key)
        if self.task is not None:
            intervention=dict(input=key.lower(),phase=self.child_kind or 'port') if key!='F12' else None
            self.end_task(result,intervention=intervention)
        else:
            self.result=result
        self.note('hotkey_stop',key=key)
        record(ROOT,'hotkey_stop',key=key,prior_failures=self.failures)

    def stop_after_battle(self,source):
        if self.task is None or self.task.get('stop_after_battle'):return
        # Keep the running controller and its input toggle alive. Only the
        # current task is shortened, never the user's saved task options.
        self.task.setdefault('stop_key',self.stop_keys.key_name)
        self.task['stop_after_battle']=True
        self.task['exit_when_done']=False
        self.note('stop_after_battle',source=source)

    def client_click(self, xy):
        task=self.task
        hwnd=self.play_hwnd
        if not task or not task.get('guard') or not hwnd:
            return True
        # The hook provides a physical screen point. Test it before a drag
        # changes the client origin. No other window's identity is recorded.
        with physical_client_coordinates(user):
            pt=POINT(*xy)
            hit=user.WindowFromPoint(pt)
            if not hit:
                return True
            root=user.GetAncestor(hit,2)  # GA_ROOT
            if root and root!=hwnd:
                return False
            bounds=RECT()
            if not root or not user.ScreenToClient(hwnd,C.byref(pt)) or not user.GetClientRect(hwnd,C.byref(bounds)):
                return True
            return 0<=pt.x<bounds.right and 0<=pt.y<bounds.bottom

    def outside_intervention(self, state):
        """An operator click/key press while the task is outside a battle (port, queue, post-battle)."""
        now = time.monotonic()
        if self.resting():
            self.outside_since = None
            return None
        outside = not state.get('in_battle') or self.child_kind in ('dead_exit','final_port')
        if not outside:
            self.outside_since = None
            return None
        if self.outside_since is None:
            self.outside_since = now
        if self.operator is None:
            return None
        event = self.operator.since(max(self.outside_since, self.task_started_at) + OUTSIDE_GRACE_SECONDS)
        if event is None:
            return None
        submitted=self.queued_at(state)
        if submitted is not None and event['at']>=submitted:
            return None
        return dict(input=event['kind'], detail=event['detail'], seconds_ago=round(now - event['at'], 2),
                    phase=self.child_kind or ('port' if not state.get('in_battle') else 'battle'))

    def read_heartbeat(self,reader):
        """Reread a torn snapshot. Never authorize work from cached task state."""
        self.heartbeat_error='missing'
        for attempt,delay in enumerate((0.,.004,.012,.032)):
            if delay:time.sleep(delay)
            try:
                value=reader()
            except (OSError,json.JSONDecodeError,UnicodeError) as error:
                self.heartbeat_error=type(error).__name__
                value=None
            if value is not None:
                if attempt:self.note('heartbeat_read_recovered',retries=attempt)
                return value
            if self.task is None and not getattr(self,"pending_start",None):break
        return None

    def state(self, window, *, observing_pid=None):
        # The mod shares files and preference tokens across Windows logons.
        # Never arm a later local window from an unowned login or button press.
        if not window and observing_pid is None:
            self.transition('client','no_matching_window')
            self.reject_start('找不到安装目录对应的游戏窗口')
            return None
        pid = window[1] if window else observing_pid
        born = process_start_ns(pid)
        if born is None:
            self.transition('client','missing_process_time')
            self.reject_start('无法读取游戏进程启动时间')
            return None
        identity = (pid, born)
        if self.client != identity:
            if not window:return None
            self.reject_start('游戏进程已更换')
            self.end_task('游戏进程已更换，任务结束')
            if not sole_client(pid):
                self.transition('client','sole_client_check_failed',game_pid=pid)
                return None
            self.client = identity
            self.run_seen = self.halt_seen = self.session = None
        try:
            state = self.read_heartbeat(lambda:current_json(STATE, born))
        except (OSError, ValueError) as error:
            self.transition('client','heartbeat_'+type(error).__name__)
            if self.pending_start and time.monotonic()>=self.pending_start[0]+2:
                self.reject_start('读取模组心跳失败：'+type(error).__name__)
            return None
        if state is None:
            self.transition('client','heartbeat_'+self.heartbeat_error)
            if self.pending_start and time.monotonic()>=self.pending_start[0]+2:
                self.reject_start('模组心跳不可读：'+self.heartbeat_error)
            return None
        if (not isinstance(state,dict) or state.get('schema') != 3 or not state.get('session')
                or type(state.get('at')) not in (int,float)):
            self.transition('client','invalid_heartbeat')
            self.reject_start('模组心跳格式错误')
            return None
        age = time.time() - state['at']
        if not -5 <= age <= FRESH_SECONDS:
            self.transition('client','stale_heartbeat',age=round(age,2),
                            panel_open=state.get('panel_open'),seq=state.get('seq'))
            self.reject_start('游戏心跳已过期或时钟异常')
            return None
        if self.session and state['session'] != self.session and not sole_client(pid):
            self.transition('client','session_not_unique')
            self.reject_start('更换会话后无法确认唯一客户端')
            return None
        if not window:return state
        self.transition('client','ready',game_pid=pid,entry=state.get('control_mode'))
        if not state.get('in_battle'):
            if state.get('panel_seq'):
                self.transition('panel', (pid,state['panel_seq'],bool(state.get('panel_open'))),
                                opened=bool(state.get('panel_open')),seq=state.get('seq'))
            self.transition('daemon_card',state.get('daemon_read_error') or 'no_read_error')
            self.transition('mod','reported_error' if state.get('error') else 'connected',
                            entry=state.get('control_mode'),ready=state.get('prefs_ready'))
        return dict(state, age=age)

    # ---- task lifecycle ----------------------------------------------------------------------
    def bind_login(self):
        # Commit before arming ANY start. A mod reload can change its session
        # nonce without changing the game. Never replay old run/stop tokens.
        path = STATUS.with_name('duty-checkpoint.json')
        identity = list(self.client)
        self.recovered_count = 0
        self.checkpoint = None
        try:
            try:
                previous = json.loads(path.read_bytes())
                if (not isinstance(previous, dict) or previous.get('schema') != 1
                        or not isinstance(previous.get('client'), list)
                        or len(previous['client']) != 2
                        or not all(type(v) is int and v > 0 for v in previous['client'])):
                    raise ValueError('bad duty checkpoint')
            except FileNotFoundError:
                previous = {}
            if previous.get('client') == identity:
                self.checkpoint = previous
                self.recovered_count = previous.get('completed', 0)
                self.result = '已重连，等待手动开始'
                if previous.get('count'):
                    self.result = '已重连，上次完成 %s/%s 局，请核对后重新开始' % (
                        self.recovered_count, previous['count'])
                self.trace('reconnected_idle', completed=self.recovered_count)
                return False
            claim = dict(schema=1, client=identity, completed=0)
            write_json(path, claim)
            self.checkpoint = claim
            return True
        except (OSError, ValueError) as exc:
            self.result = '任务记录异常，已禁用本次自动开始'
            self.trace('login_claim_failed', reason=repr(exc))
            return False

    def save_progress(self):
        if getattr(self, 'checkpoint', None) is None or not self.task:
            return
        self.checkpoint.update(completed=self.task['completed'], count=self.task['count'])
        try:
            write_json(STATUS.with_name('duty-checkpoint.json'), self.checkpoint)
        except OSError as exc:
            self.trace('progress_write_failed', reason=repr(exc))

    def resting(self):
        course = getattr(self, 'course', None)
        return bool(course and course.rest and getattr(self, 'task', None))

    def next_label(self):
        """What the task does after the present battle or return."""
        course = getattr(self, 'course', None)
        if course and not self.task.get('research_card') and course.due(self.task['completed']):
            return '研发任务'
        step = task_step(self.task)
        return duty_label(step) if step else ''

    def fought(self):
        course = getattr(self, 'course', None)
        return self.task['completed']-(course.skipped() if course else 0)

    def tally(self):
        """Battles really played, research included. Passed over ones are named, not counted."""
        course = getattr(self, 'course', None)
        research = course.research['battles'] if course and course.research else 0
        left = self.task['completed']-self.fought()
        return '已完成 %d 局' % (self.fought()+research)+('，跳过 %d 局' % left if left else '')

    def skip_absent(self, state):
        """Pass over a card whose ship is no longer in port. True while the next step is not settled."""
        step = task_step(self.task)
        absent = state.get('absent', ())
        if step is None or absent is not None and sailable(step, absent):
            self.absent_since = None
            return False
        # The dock publishes its ships one by one after a login. Until it has any, nothing is known.
        now, unknown = time.monotonic(), absent is None
        if (getattr(self, 'absent_since', None) or (None,))[0] is not unknown:
            self.absent_since = unknown, now
        waited = now-self.absent_since[1]
        if unknown or waited < ABSENT_SECONDS:
            return waited < UNKNOWN_SECONDS
        self.absent_since = None
        fresh = self.task['completed'] == self.task.get('resumed')
        rest = step['count']-step['offset']
        self.task['completed'] += rest
        if fresh:
            self.task['resumed'] = self.task['completed']
        self.course.skip(self.task['completed'], step, rest)
        self.note('card_skipped', mode=step['mode'], ship_choice=step['ship_choice'], count=rest, reason='ship_absent')
        self.save_progress()
        return True

    def unfinished(self):
        course = getattr(self, 'course', None)
        if course is None:
            return self.task['completed'] < self.task['count']
        return course.pending(self.task['completed'], self.task['count'])

    def start_task(self, state, origin):
        research = state.get('research')
        playable = isinstance(research, dict) and (research.get('unknown') or not research['done'] and not research['missing'])
        try:
            # The research part may stand alone. Without it an empty plan stays an error.
            cards = [] if playable and saved_cards(state) == [] else freeze_plan(dict(state, daily_plan=saved_cards(state))
                                                                                 if 'daily_plan' in state else state)
        except ValueError as error:
            self.start_problem=True
            self.result = '值守计划为空或无效，请在港口重新保存'
            self.note('invalid_duty_plan', reason=str(error))
            record(STATUS.parent.parent,'invalid_duty_plan',str(error),request=getattr(self,'request_id',''))
            return
        # The native heartbeat owns both the UI and external entry.
        # Block before starting, selecting a ship, or entering a queue.
        if state.get('schema')==3 or 'battle_controls' in state:
            from wows_autopilot.battle_keys import preflight,UnboundControls
            try:
                checked=preflight(state,cards) if cards else dict(ships=())
            except UnboundControls as error:
                self.start_problem=True
                self.result='按键校准失败，'+str(error)
                self.note('control_preflight_failed',reason=self.result)
                record(STATUS.parent.parent,'control_preflight_failed',self.result,request=getattr(self,'request_id',''))
                return
            self.note('control_preflight_passed',ships=len(checked['ships']))
        self.collection = self.collection_port = None
        self.collection_owner = (state.get('session'), state.get('control_mode'),
                                 state.get('run_token'), state.get('halt_token'))
        if getattr(self, 'course', None) is None:
            self.course = Course()
        self.task = dict(origin=origin, started=now_iso(), count=sum(card['count'] for card in cards),
                         completed=self.course.begin(cards, state), daily_plan=cards, container_type=selected_type(state),
                         stop_after_battle=False,
                         guard=state.get('guard') is not False, exit_when_done=state.get('exit_when_done') is True)
        self.task['resumed'] = self.task['completed']
        self.__dict__.setdefault('start_status',{}).pop('binding',None)
        self.binding_since=None
        self.window_review_until=None
        self.task_started_at, self.outside_since = time.monotonic(), None
        self.join=None
        self.failures, self.next_launch, self.dead_exit, self.settle_until = 0, 0.0, None, 0.0
        self.takeovers, self.counted = 0, set()
        self.continuation = self.continuation_flow = None
        self.exit_origin = None
        self.start_problem=False
        self.result = '运行中'
        self.recovered_count = 0
        self.save_progress()
        self.note('task_start', **self.task)

    def end_task(self, result, window=None, *, exit_game=False, intervention=None):
        if self.task is None:
            return
        self.note('task_end', result=result, completed=self.task['completed'], count=self.task['count'])
        self.request_stop(result, intervention=intervention)
        lease=getattr(self,'ime_lease',None)
        if lease is not None:
            self.ime_lease=None
            try:
                owned=(self.play_hwnd,self.play_pid) if getattr(self,'play_hwnd',None) else None
                restored=lease.restore(owned)
                if restored:self.note('input_method',result=restored)
            except (OSError,ValueError,AttributeError):
                self.note('input_method',result='restore_unavailable')
            finally:
                lease.close()
        # Restore the user's input method first. Do not remove a match
        # directory until the last reader has finished its controlled stop.
        if getattr(self,'child',None) is None:self.close_contacts()
        self.result = result
        self.task = None
        self.join=None
        self.collection = self.collection_port = None
        self.pending_start = None
        if exit_game and window is not None and bound_game_window(window):
            self.closing = (window, time.monotonic())
            user.PostMessageW(window[0], 0x0010, 0, 0)  # WM_CLOSE
            self.note('close_game', pid=window[1])

    def daily_step(self, state, window):
        visit = self.collection
        before = (visit.stage, visit.confirmed)
        try:
            current = self.collection_port.read(return_only=True) if self.collection_port else None
            foreground = (bound_game_window(window) and user.GetForegroundWindow()==window[0]
                          and not user.IsIconic(window[0]))
            visit.tick(state, current, time.time(), foreground=foreground)
        except (KeyError, ValueError, TypeError, OSError, RuntimeError, OverflowError,
                AttributeError, IndexError) as error:
            visit.stop('collection_error')
            record(ROOT, 'daily_collection', traceback.format_exc(), reason=type(error).__name__)
        if self.stop_keys.signal.is_set():
            self.consume_stop_key()
            visit.lease = None
        if self.task and self.task.get('stop_after_battle'):
            self.end_task('已停止自动任务，不再收集补给箱')
            return
        if self.task is None:
            return
        if before != (visit.stage,visit.confirmed) or visit.done:
            self.note('daily_containers', reason=visit.reason or visit.stage,
                      completed=visit.confirmed, count=visit.target-(visit.initial.collected if visit.initial else 0),
                      box_type=visit.kind)
        if visit.done:
            result='%s，%s' % (self.tally(),visit.status())
            self.end_task(result,window if visit.safe_exit else None,
                          exit_game=visit.safe_exit and self.task['exit_when_done'])

    def complete(self, state, ok):
        """The whole plan is over and the client is back in port: collect, report, then leave if asked."""
        course = getattr(self, 'course', None)
        problem = course.research['problem'] if course and course.research else None
        whole = ok and not problem and not self.unfinished()
        # A plan without a single ship left is no finished day, so the game stays open.
        idle = not self.fought() and self.task['completed'] > 0 and not (course and course.research)
        if course and whole:
            course.reset() if idle else course.finish()
        # Only the last card, with the original running owner, can collect.
        if (ok and self.task.get('container_type') and self.exit_origin
                and not self.task.get('stop_after_battle') and not self.unfinished()):
            if (not state or self.exit_origin != (state.get('session'),state.get('battle_seq'))
                    or self.collection_owner != (state.get('session'),state.get('control_mode'),
                                                 state.get('run_token'),state.get('halt_token'))
                    or state.get('in_battle') is not False
                    or state.get('run_token')!=self.run_seen or state.get('halt_token')!=self.halt_seen
                    or selected_type(state)!=self.task['container_type']):
                self.end_task('已回港，任务或补给箱设置已改变，未领取')
                return
            try:
                self.collection=DailyCollection(state,time.time())
            except ValueError:
                self.end_task('已回港，补给箱设置无效，未领取')
                return
            self.collection_port=PortFlow.installed(STATE.parent.parent/'TelemetryProbe')
            self.note('daily_containers',reason='review',battle_seq=self.exit_origin[1])
            return
        battles = self.tally()
        result='%s，%s' % (battles,'已返回港口' if ok else '未能确认回港，已停止')
        if problem:
            self.start_problem=True
            result='%s，研发任务未完成：%s' % (battles,problem)
        elif idle:
            self.start_problem=True
            result='计划中的舰船均不可用'
        self.end_task(result,game_window() if ok else None,
                      exit_game=whole and not idle and self.task['exit_when_done'])

    def take_card(self, state, card):
        if card is None:
            return False
        try:
            from wows_autopilot.battle_keys import preflight, UnboundControls
            preflight(state, [card])
        except UnboundControls as error:
            self.course.block('按键校准失败，'+str(error))
            return False
        self.task['research_card'] = card
        return True

    def between_battles(self, state):
        """In port with nothing running: pauses, and the research part. True while neither is ready."""
        course = getattr(self, 'course', None)
        if course is None:
            return False
        pace = state.get('pace') or {}
        was, in_battle = course.rest, bool(state.get('in_battle'))
        # A match already running is played first. A pause may only begin in port.
        if (was is not None or not in_battle) and course.hold(pace, in_battle):
            if was is None:self.note('rest_started', reason=course.rest['kind'])
            return True
        if was is not None:
            self.note('rest_finished', reason=was['kind'])
            self.task_started_at, self.outside_since = time.monotonic(), None
        if self.task.get('research_card'):
            return False
        if in_battle:
            # Started during a match: it is taken over like one of any other card.
            return course.due(self.task['completed']) and not self.take_card(state, course.adopt(state))
        if course.due(self.task['completed']):
            before = course.research['stage']
            info = state.get('research')
            if (before=='prepare' and isinstance(info,dict) and info.get('covered') and state.get('research_ticket')==course.research['ticket']
                    and course.research.get('returns',0)<2):
                # The day's reward page lies over the port. The verified return closes it, as before any battle.
                self.battle_key = self.battle_key or (state.get('session'),state.get('battle_seq'))
                course.research.update(since=time.monotonic(),returns=course.research.get('returns',0)+1)
                self.return_before_reentry('reward_page')
                return True
            card = course.prepare(state, self.task['completed'])
            if course.research['stage'] != before:
                self.note('research_stage', reason=course.research['problem'] or course.research['stage'],
                          ship_choice=card and card['ship_choice'])
            return not self.take_card(state, card)
        if not self.unfinished():
            self.complete(state, True)
            return True
        # The saved cards return to the heartbeat once the research lease is gone.
        return state.get('research_ticket') is not None or self.skip_absent(state)

    def finish_closing(self):
        if self.closing is None:
            return
        (hwnd, pid), since = self.closing
        if not user.IsWindow(hwnd) or not bound_game_window((hwnd, pid)):
            self.closing = None
            return
        elapsed = time.monotonic() - since
        if elapsed > 60:
            subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'], capture_output=True)
            self.note('close_game_forced', pid=pid)
            self.closing = None
        elif elapsed > 30:
            subprocess.run(['taskkill', '/PID', str(pid)], capture_output=True)

    # ---- controller runs ---------------------------------------------------------------------
    def rebind(self, window):
        hwnd, pid = window
        # Sample client size and DPI before each run even when the window
        # handle survives a change of resolution in port.
        if user.GetForegroundWindow() != hwnd:
            self.transition('binding','waiting_for_foreground')
            return False
        if not bound_game_window(window):
            self.transition('binding','window_binding_mismatch')
            return False
        result = subprocess.run([str(PYTHON), str(ROOT / 'tools/bind_foreground_game.py')], cwd=ROOT,
                                capture_output=True, text=True, encoding='utf-8', errors='replace',
                                creationflags=subprocess.CREATE_NO_WINDOW)
        # A new helper must not inherit geometry if the desktop changed owners.
        same = user.GetForegroundWindow() == hwnd and bound_game_window(window)
        binding = read_json(BINDING) if same and result.returncode == 0 else None
        ok = isinstance(binding,dict) and binding.get('hwnd') == hwnd and binding.get('pid') == pid
        self.transition('binding','ready' if ok else 'helper_failed' if result.returncode else
                        'window_changed' if not same else 'receipt_mismatch',code=result.returncode)
        self.note('rebind', ok=ok, same_foreground=same)
        if result.returncode:
            record(ROOT,'rebind',result.stdout+'\n'+result.stderr,code=result.returncode)
        return ok

    def close_contacts(self):
        worker=self.__dict__.pop('contact_worker',None)
        if worker is not None:
            try:
                worker.close()
            except (OSError,subprocess.SubprocessError) as exc:
                self.note('contact_cleanup_failed',reason=str(exc))

    def launch(self, kind):
        if self.task and self.task.get('stop_after_battle') and kind!='take_over':
            self.end_task(f"已按 {self.task['stop_key']}，本局后停止自动任务")
            return
        STOP.unlink(missing_ok=True)
        WORK.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        self.child_log = WORK / f'{stamp}-{kind}.log'
        if self.task and self.task.get('final_port') and kind!='final_port':
            raise RuntimeError('final port cannot queue')
        if kind in ('dead_exit','results_exit','final_port'):
            command = [str(VISION), str(ROOT / 'tools/leave_dead_battle.py'), '--evidence', str(WORK / f'{stamp}-menu')]
            if kind=='results_exit':
                command.extend(['--results-only',str(self.battle_key[1])])
            elif kind=='final_port':
                command.extend(['--final-port',str(self.battle_key[1])])
        else:
            arguments = (['--execute', '--take-over', '--queue-wait-seconds', '120'] if kind == 'take_over' else
                         ['--execute', '--next-battle', '--auto-queue', '--queue-wait-seconds', '600'])
            command = [str(PYTHON), '-u', str(ROOT / 'tools/run_asymmetric_battle.py'), *arguments]
        environment = dict(os.environ, WOWS_AUTO_TASK='1', PYTHONUTF8='1', WOWS_START_REQUEST=getattr(self,'request_id',''),
                           WOWS_FOCUS_SESSION=self.session or '',
                           WOWS_FOCUS_RUN=str(self.run_seen if self.run_seen is not None else 0),
                           WOWS_FOCUS_HALT=str(self.halt_seen if self.halt_seen is not None else 0))
        from wows_autopilot.client_data.worker import VARIABLE,DutyWorker
        from wows_autopilot.client_data.profile import local_required
        environment.pop(VARIABLE,None)
        if kind in ('next_battle','take_over') and local_required(ROOT):
            worker=getattr(self,'contact_worker',None)
            try:
                if worker is None or worker.process.poll() is not None:
                    self.close_contacts()
                    self.contact_worker=worker=DutyWorker(ROOT)
                environment[VARIABLE]=worker.token
            except (ValueError,OSError,subprocess.SubprocessError) as exc:
                self.note('contact_preflight_failed',reason=str(exc))
                self.end_task('本地舰船资料不可用，请在启动器修复或迁移')
                return
        environment.pop('WOWS_DUTY_STEP',None)
        environment.pop(HANDOFF_ENV,None)
        environment.pop(IME_ENV,None)
        if self.task.get('guard'):
            if getattr(self,'ime_lease',None) is None:
                self.ime_lease=ImeLease.create()
            environment[IME_ENV]=self.ime_lease.name
        environment.pop('WOWS_DOCK_TICKET',None)
        self.dock_ticket=None
        # Keep the same mapping from a direct re-entry to the corresponding
        # take-over. Never hand it to a return worker or a later queue.
        if kind=='take_over':
            join=getattr(self,'join',None)
            if not (join and self.battle_key==(join[0],join[1]+1) and join[2].submitted is not None):
                self.join=None
        else:
            self.join=None
            if kind in ('next_battle','dead_exit','results_exit'):
                origin=getattr(self,'last_play_state',None) or {}
                serial=origin.get('battle_seq')
                if origin.get('session')==self.session and type(serial) is int and serial>=0:
                    self.join=(self.session,serial,DutyHandoff.create())
        if self.join:
            environment[HANDOFF_ENV]=self.join[2].name
        step=task_step(self.task)
        if kind in ('take_over','next_battle') and step:
            environment['WOWS_DUTY_STEP']=json.dumps(step,separators=(',',':'))
            self.note('duty_step', **{k:v for k,v in step.items() if k!='token'})
            if kind=='next_battle' and self.join:
                self.dock_ticket=os.urandom(12).hex()
                environment['WOWS_DOCK_TICKET']=self.dock_ticket
        environment.pop('WOWS_EXIT_SERIAL',None)
        environment.pop('WOWS_WAIT_SUNK',None)
        if kind=='final_port':
            environment['WOWS_FINAL_SESSION']=self.battle_key[0]
            if self.task.get('reentry_via_port'):
                environment['WOWS_WAIT_SUNK']=str(int(CONTINUE_WAIT_SECONDS))
        if kind in ('dead_exit','results_exit'):
            environment['WOWS_EXIT_SERIAL']=str(self.battle_key[1])
        command[1:1] = ['-X','utf8','-X','faulthandler']
        with self.child_log.open('wb') as handle:
            self.child = subprocess.Popen(command, cwd=ROOT, env=environment, stdout=handle, stderr=subprocess.STDOUT,
                                          creationflags=subprocess.CREATE_NO_WINDOW)
        self.child_kind, self.stop_sent = kind, None
        self.exit_origin = self.battle_key if kind in ('dead_exit','results_exit','final_port') else None
        self.note('launch', run=kind, pid=self.child.pid)

    def schedule_replay(self, text):
        # Trust only the structured, post-seal receipt, never arbitrary capture IDs in logs.
        for line in reversed(text.splitlines()):
            if not line.startswith('{') or '"verified_replay_frames"' not in line:
                continue
            try:
                receipt=json.loads(line)
                count=receipt.get('verified_replay_frames')
                capture=receipt.get('replay_capture')
                sha=receipt.get('replay_sha256')
                if (type(count) is int and count>0 and isinstance(capture,str) and CAPTURE.fullmatch(capture)
                        and isinstance(sha,str) and re.fullmatch('[0-9a-f]{64}',sha)):
                    self.archiver.submit(capture,sha)
                    return
            except (ValueError,RuntimeError,AttributeError):
                continue

    def reap(self, state):
        code = self.child.poll()
        if code is None:
            return
        kind, graceful = self.child_kind, self.stop_sent is not None
        try:
            text = self.child_log.read_text(encoding='utf-8', errors='replace')
        except OSError:
            record(ROOT,'child_log_read',traceback.format_exc(),run=kind,code=code)
            text = ''
        completion = None
        no_decisions = False
        departure = None
        for line in reversed(text.splitlines()):
            if line.startswith('{') and '"completion"' in line:
                try:
                    summary = json.loads(line)
                    if not isinstance(summary,dict):continue
                    completion = summary.get('completion')
                    if kind in ('next_battle','take_over'):
                        departure = summary.get('departure_feedback')
                    no_decisions = (kind in ('next_battle','take_over') and
                                    summary.get('accepted_decisions')==0 and
                                    type(summary.get('recovered_errors')) is int and
                                    summary['recovered_errors']>=3)
                    # A brief press can be sampled by the battle process
                    # between two daemon polls. Honor its final receipt too.
                    control=summary.get('operator_control')
                    if kind in ('next_battle','take_over') and isinstance(control,dict):
                        toggles=control.get('toggles')
                        if isinstance(toggles,list):
                            for toggle in toggles:
                                if isinstance(toggle,dict) and toggle.get('source')=='hotkey':
                                    if self.task and toggle.get('toggle_key'):
                                        self.task.setdefault('stop_key', toggle['toggle_key'])
                                    self.stop_after_battle('controller_receipt')
                                    break
                except ValueError:
                    pass
                break
        if code==0 and kind in ('next_battle','take_over'):
            self.schedule_replay(text)
        captures = sorted(set(CAPTURE.findall(text)))
        tail = text[-600:]
        if code != 0 and (completion!='port_preparation_blocked' or summary.get('reason') in
                           ('port_not_verified','port_return_unconfirmed','menu_cursor_unconfirmed','native_start_rejected')):
            record(ROOT,'run_exit',text,run=kind,code=code,graceful_stop=graceful,
                   pid=self.child.pid,attempt=self.failures+1)
        self.note('run_exit', run=kind, code=code, completion=completion, graceful_stop=graceful,
                  captures=captures, tail=None if code == 0 else tail[-300:])
        self.child = self.child_kind = None
        if self.task is None:self.close_contacts()
        STOP.unlink(missing_ok=True)
        # Clean pipeline: only the verified structured replay survives a run.
        # The runner verifies and compacts the matching capture. Do not
        # erase evidence after a failed or incomplete verification.
        legacy_cleanup=os.environ.get('WOWS_REPLAY_ONLY','1')=='legacy'
        for capture in captures if legacy_cleanup else ():
            try:
                self.note('clean', **clean_capture(capture))
            except Exception as error:
                record(ROOT,'clean_failed',traceback.format_exc(),capture=capture)
                self.note('clean_failed', capture=capture, error=repr(error))
        if captures and legacy_cleanup:
            try:
                self.note('prune_sources', removed=prune_source_objects())
            except Exception as error:
                record(ROOT,'prune_failed',traceback.format_exc())
                self.note('prune_failed', error=repr(error))
        if kind in ('dead_exit','results_exit','final_port'):
            shutil.rmtree(WORK / (self.child_log.stem.rsplit('-', 1)[0] + '-menu'), ignore_errors=True)
        try:
            self.child_log.unlink()
        except OSError:
            pass
        if self.task is None:
            return
        if 'F12 emergency stop' in tail:
            self.end_task('F12 硬急停：任务已停止')
            return
        if no_decisions:
            self.end_task('本局决策连续异常且未接管，已停止后续排队，请检查异常日志')
            return
        if kind == 'next_battle' and completion == 'port_preparation_blocked':
            reason=summary.get('reason')
            self.trace('port_blocked',reason=reason,observation=summary.get('observation'))
            message={'wait_for_ship':'指定舰船未拥有或当前不可用',
                     'port_not_verified':'无法确认港口或加入战斗按钮',
                     'port_return_unconfirmed':'未收到回港确认，未重复请求',
                     'menu_cursor_unconfirmed':'鼠标未到达已确认的按钮，未点击',
                     'native_start_rejected':'出航前港口状态已变化，未发送出航动作',
                     'wait_for_mode':'当前计划的战斗模式未开放',
                     'schedule_changed':'值守计划已更改，请重新开始',
                     'unconfirmed_native_port':'客户端未确认返回港口主页',
                     'unconfirmed_native_mode':'客户端未确认模式切换',
                     'unconfirmed_native_ship':'客户端未确认选船'}.get(reason,'港口准备未完成')
            self.start_problem=True
            self.end_task(message+'，已停止任务')
            return
        if kind == 'next_battle' and completion == 'matchmaking_returned':
            self.end_task('匹配后已回到港口，任务已停止，未重复排队')
            return
        if (kind=='next_battle' and code!=0 and completion not in BATTLE_DONE
                and not (state and state.get('in_battle') is True)
                and any((ROOT/'evidence/telemetry/trials'/capture/'port-queue-attempt.json').exists()
                        for capture in captures)):
            # The button may have reached the game even if the worker died
            # before the HUD arrived. A new capture must not click it again.
            self.end_task('排队请求已登记但未收到开局回执，未重复排队')
            return
        if kind=='final_port':
            verified=False
            for row in text.splitlines():
                if '"verified_port"' not in row:continue
                try:receipt=json.loads(row)
                except ValueError:continue
                if (isinstance(receipt,dict) and receipt.get('verified_port') is True and
                        receipt.get('queue_clicks')==0 and self.exit_origin and
                        self.exit_origin==(self.session,receipt.get('battle_serial'))):
                    verified=True
            ok=code==0 and verified
            if self.task.get('reentry_via_port')=='reward_page':
                # Another mode may be selected here. What counts is that the page is gone.
                ok=ok or ((state or {}).get('research') or {}).get('covered') is False
            self.note('final_port_receipt',verified=ok)
            if self.task.get('departure_blocked'):
                self.end_task('本局起步始终无船钟回执，%s，已停止值守' % ('已回港' if ok else '未能确认回港'))
                return
            if ok and (self.task.get('switch_port') or self.task.get('reentry_via_port')):
                # Only the zero-queue return receipt releases the next card.
                # This branch must never exit the game, even for exit_when_done.
                via_port=self.task.get('reentry_via_port')
                if (not state or self.exit_origin!=(state.get('session'),state.get('battle_seq'))
                        or state.get('in_battle') is not False or self.task.get('stop_after_battle')
                        or not self.unfinished() or self.battle_key!=self.exit_origin):
                    self.end_task('回港时任务或对局已改变，未继续排队')
                    return
                for field in ('switch_port','final_port','return_started','reentry_via_port') + (
                        () if via_port else ('research_card',)):
                    self.task.pop(field,None)
                self.dead_exit = self.continuation = self.continuation_flow = None
                self.failures = 0
                self.settle_until = self.next_launch = time.monotonic()+1.
                self.note('reentry_port_verified' if via_port else 'card_changed',
                          completed=self.task['completed'], next=self.next_label())
                return
            self.complete(state,ok)
            return
        if kind in ('dead_exit','results_exit'):
            self.dead_exit = None
            now = time.monotonic()
            self.continuation = Continuation.from_log(text, self.exit_origin, now + CONTINUE_WAIT_SECONDS)
            self.continuation_flow = None
            if self.continuation:
                self.continuation_flow = PortFlow.installed(STATE.parent.parent/'TelemetryProbe')
                self.note('continue_requested', battle_seq=self.exit_origin[1], child_code=code)
            else:
                reason=unposted_continuation(text,code,self.exit_origin)
                # Never infer a missed down from a process exit or a
                # missing log. A negative receipt only authorizes return
                # from the very same match, never a second direct requeue.
                if (not reason or graceful or not state or self.task.get('stop_after_battle')
                        or self.exit_origin!=self.battle_key or self.exit_origin[0]!=self.session
                        or self.exit_origin!=(state.get('session'),state.get('battle_seq'))
                        or not self.unfinished()):
                    self.end_task('再战回执或会话未确认，已停止重复排队')
                    return
                self.return_before_reentry(reason)
                return
            self.settle_until = now + (DEAD_EXIT_SETTLE_SECONDS if code == 0 else 0)
            self.next_launch = now + (1 if code == 0 else 10)
            return
        if completion in BATTLE_DONE:
            key = self.battle_key or ('run', captures[0] if captures else now_iso())
            if key not in self.counted:
                self.counted.add(key)
                course=getattr(self,'course',None)
                step=task_step(self.task)
                if self.task.get('research_card'):
                    course.research['battles'] += 1
                    course.battle(self.task['completed'],'研发任务 · '+duty_label(step).rsplit(' ',1)[0].split(' · ',1)[1]+' 第 %d 局' % course.research['battles'])
                else:
                    self.task['completed'] += 1
                    if course:course.battle(self.task['completed'],duty_label(step) if step else '完成 1 局')
                self.save_progress()
            self.takeovers = MAX_TAKEOVERS_PER_BATTLE
            if self.task.get('stop_after_battle'):
                self.dead_exit=None
                self.end_task('%s，因局内按过 %s，自动任务已停止' % (self.tally(),self.task['stop_key']))
                return
            if state and self.battle_key == (state.get('session'),state.get('battle_seq')):
                # onBattleQuit may already have fired while ResultsScreen is still on top.
                self.dead_exit = key
            # An accepted OS key packet or a normal battle end cannot prove
            # the game ever accepted propulsion. Only independently timed
            # missed steps count. A late HUD detent clears this condition.
            if (isinstance(departure,dict) and departure.get('neutral_since_start') is True
                    and type(departure.get('unanswered_steps')) is int and departure['unanswered_steps']>=4):
                self.task['departure_blocked']=True
                self.note('departure_unconfirmed',battle_seq=key[1],reason='no_telegraph_receipt')
                record(ROOT,'departure_unconfirmed',json.dumps(departure),run=kind,code=code)
            course=getattr(self,'course',None)
            switch = not self.task.get('departure_blocked') and self.unfinished() and bool(
                self.task.get('research_card') or requires_switch(self.task)
                or course and (course.due(self.task['completed']) or course.limit((state or {}).get('pace') or {})))
            if switch or self.task.get('departure_blocked') or not self.unfinished():
                if not state or not self.battle_key or self.battle_key!=(state.get('session'),state.get('battle_seq')):
                    self.end_task('%s，回港会话已变更' % self.tally())
                    return
                if switch:self.task['switch_port']=True
                self.task['final_port']=True
                self.final_port_deadline=time.monotonic()+95.
                self.continuation=self.continuation_flow=None
                self.note('switch_port_pending' if switch else 'final_port_pending',battle_seq=key[1])
                return
        if self.task.get('stop_after_battle'):
            self.end_task('本局控制器已结束，因局内按过 %s，不再自动接管或排队' % self.task['stop_key'])
            return
        if code == 0 or graceful or completion in BATTLE_DONE:
            self.failures = 0
            self.next_launch = time.monotonic() + 3
        else:
            if kind == 'next_battle':
                self.takeovers = 0  # the battle (if still shown) may be taken over again
            delay = FAILURE_BACKOFF[min(self.failures, len(FAILURE_BACKOFF) - 1)]
            self.failures += 1
            self.next_launch = time.monotonic() + delay

    def return_before_reentry(self, reason):
        self.dead_exit=None
        self.task.update(final_port=True,reentry_via_port=reason)
        self.final_port_deadline=time.monotonic()+95.+CONTINUE_WAIT_SECONDS
        self.note('reentry_via_port',reason=reason,battle_seq=self.battle_key[1])

    def request_stop(self, reason, *, intervention=None):
        if self.child is None:
            return
        if self.stop_sent is None:
            stop = dict(at=now_iso(), reason=reason)
            if intervention:
                stop['operator_intervention'] = intervention
            write_json(STOP, stop)
            self.stop_sent = time.monotonic()
            self.note('stop_requested', reason=reason, run=self.child_kind)
        elif time.monotonic() - self.stop_sent > GRACE_SECONDS:
            subprocess.run(['taskkill', '/PID', str(self.child.pid), '/T', '/F'], capture_output=True)
            self.note('run_terminated', reason='graceful stop timeout', pid=self.child.pid)
            self.child.wait(10)

    def maintain_foreground(self, window):
        task=self.task
        if (not window or not task or self.resting() or not task.get('guard') or self.stop_keys.signal.is_set()
                or not bound_game_window(window)):
            return
        join=getattr(self,'join',None)
        # Matchmaking has no HUD receipt yet. A manual request must already
        # release foreground ownership, including during a direct re-entry.
        if join and getattr(join[2],'requested_manual',False) is True:
            return
        # Do not undo a verified controller's deliberate loss of activation
        # on the very next 100 ms guard tick. Bound this even if it exits.
        if (join and self.child_kind in ('next_battle','take_over')
                and getattr(join[2],'reactivating',False) is True):
            if getattr(self,'activation_owner',None) is not join[2]:
                self.activation_owner=join[2]
                self.activation_until=time.monotonic()+1.25
            if time.monotonic()<self.activation_until:return
        else:
            self.activation_owner=None
        if task.get('stop_after_battle') and self.child_kind in ('next_battle','take_over'):
            status=read_json(ROOT/'output/live-battle-status.json') or {}
            if (status.get('operator_control') or {}).get('manual') is True:
                return
        if bring_to_front(*window):
            self.focus_attempts+=1
            restored=user.GetForegroundWindow()==window[0] and bound_game_window(window)
            if restored:self.focus_restores+=1
            if restored or self.focus_attempts==1 or self.focus_attempts%10==0:
                self.note('foreground_guard',phase=self.child_kind or ('continuation' if self.continuation else 'between_runs'),
                          restored=bool(restored),attempts=self.focus_attempts)

    def wait_for_next_step(self):
        # Keep the fast foreground path alive even in the gaps between
        # short-lived owners. The usual heartbeat/publish cadence stays 2 Hz.
        deadline=time.monotonic()+.5
        while True:
            remaining=deadline-time.monotonic()
            if remaining<=0:return
            task=self.task
            guarded=task and task.get('guard') and self.play_hwnd and not self.resting()
            if self.stop_keys.signal.wait(min(.1,remaining) if guarded else remaining):return
            if not guarded or self.task is not task:return
            if user.GetForegroundWindow()==self.play_hwnd and not user.IsIconic(self.play_hwnd):continue
            # The primary step deals with halt tokens, session changes and
            # operator intervention before any new child can be launched.
            state=read_json(STATE)
            if (not isinstance(state,dict) or state.get('session')!=self.session
                    or state.get('halt_token')!=self.halt_seen or state.get('guard') is not True
                    or type(state.get('at')) not in (int,float) or not -1<=time.time()-state['at']<=FRESH_SECONDS
                    or self.outside_intervention(state)):
                return
            self.maintain_foreground((self.play_hwnd,self.play_pid))

    # ---- main step ---------------------------------------------------------------------------
    def step(self):
        window = game_window()
        missing_pid=None
        if window is None and self.task is not None and self.play_hwnd is not None:
            time.sleep(.012)
            again=game_window()
            prior=(self.play_hwnd,self.play_pid)
            if again==prior:
                window=again
                self.note('game_window_read_recovered')
            elif (again is None and self.task.get('guard') and user.IsWindow(prior[0])
                  and bound_game_window(prior) and self.client==(prior[1],process_start_ns(prior[1]))):
                # A still-owned HWND can be hidden briefly during a move.
                # Keep checking its live heartbeat. Never rebind via a
                # different foreground application or a replacement process.
                window=prior
            elif (again is None and self.task.get('guard') and self.client
                  and self.client[0]==prior[1]):
                missing_pid=prior[1]
        if self.window_review_until is not None and self.task:
            if time.monotonic()>=self.window_review_until:
                self.end_task('游戏窗口持续不可用，未重复排队')
            elif window is None:
                missing_pid=self.client[0]
            elif window[1]!=self.client[0] or not bound_game_window(window):
                self.end_task('游戏窗口身份已改变，未继续任务')
            else:
                self.note('window_restored',run=self.child_kind)
                self.window_review_until=None
        self.play_hwnd = window[0] if window else None
        self.play_pid = window[1] if window else None
        # A renderer may briefly destroy its HWND at a scene transition.
        # Read only a fresh heartbeat from the very same live process.
        # Never retain an old HWND for activation or launch during the gap.
        if missing_pid is not None and self.task:
            self.consume_stop_key()
            state=self.state(None,observing_pid=missing_pid) if self.task else None
            if (state and state.get('session')==self.session and state.get('guard') is True
                    and state.get('run_token')==self.run_seen and state.get('halt_token')==self.halt_seen
                    and not self.task.get('stop_after_battle') and not self.outside_intervention(state)):
                if self.window_review_until is None:
                    self.window_review_until=time.monotonic()+WINDOW_REVIEW_SECONDS
                    self.note('window_review',run=self.child_kind)
                return state,None
            if self.task:
                self.note('client_evidence_lost',window_present=False,heartbeat_present=state is not None,
                          process_present=self.client==(missing_pid,process_start_ns(missing_pid)))
                self.end_task('游戏窗口或值守状态已改变，未继续排队')
            return state,None
        state = self.state(window)
        self.archiver.in_battle(bool(state.get('in_battle')) if state else self.child is not None)
        self.finish_closing()
        if state:
            self.last_play_state=state
            run, halt = state.get('run_token', 0), state.get('halt_token', 0)
            if state['session'] != self.session:
                self.reject_start('游戏会话已更换')
                self.request_id=''
                self.trace('session_baseline',entry=state.get('control_mode'),ready=state.get('prefs_ready'),seq=state.get('seq'))
                if self.session is not None:
                    self.end_task('游戏会话已更换，任务结束')
                self.session = state['session']
                self.run_seen, self.halt_seen = run, halt
                self.await_login_prefs=self.bind_login()
                self.loading_tokens=not state.get('prefs_ready',True)
            if getattr(self,'loading_tokens',False):
                # Initial zeros are placeholders. Loading persisted preferences
                # must not turn yesterday's run counter into a fresh click.
                self.run_seen, self.halt_seen = run, halt
                self.loading_tokens=not state.get('prefs_ready',True)
            if getattr(self,'await_login_prefs',False) and (state.get('prefs_ready',True)
                    or run!=self.run_seen or halt!=self.halt_seen or self.task is not None):
                self.await_login_prefs=False
                if (run == self.run_seen and halt == self.halt_seen and not state.get('in_battle')
                        and state.get('login_start') and float(state.get('uptime') or 0) < LOGIN_WINDOW_SECONDS):
                    self.pending('login',state)
            if run != self.run_seen:
                self.run_seen = run
                self.pending('window',state)  # let the saved settings land first
            if halt != self.halt_seen:
                self.halt_seen = halt
                self.reject_start('用户停止了任务')
                self.end_task('已在窗口中停止任务')
        self.consume_stop_key()
        if self.child is not None:
            self.reap(state)
        if self.pending_start and time.monotonic() >= self.pending_start[0] and state and window and self.task is None:
            if self.child is not None:self.reject_start('上一任务进程尚未退出')
            elif not sole_client(window[1]):self.reject_start('无法确认当前会话只有一个游戏客户端')
            elif not bound_game_window(window):self.reject_start('窗口与游戏进程或安装路径不匹配')
            elif self.client != (window[1], process_start_ns(window[1])):self.reject_start('游戏进程身份已变化')
            else:
                origin=self.pending_start[1]
                self.pending_start=None
                self.trace('window_verified',game_pid=window[1])
                self.start_task(state,origin)
        if self.task is None:
            self.request_stop('no task')
            return state, window
        if state is None or window is None:
            self.note('client_evidence_lost',window_present=window is not None,heartbeat_present=state is not None)
            self.end_task('游戏窗口不可用，任务结束' if window is None else '游戏心跳不可用，任务结束')
            return state, window
        intervention = self.outside_intervention(state)
        if intervention:
            if self.failures:
                record(ROOT,'operator_after_failure',input=intervention['input'],prior_failures=self.failures)
            self.note('operator_intervention', **intervention)
            self.end_task(INTERVENTION_RESULT, intervention=intervention)
            return state, window
        self.task['guard'] = state.get('guard') is not False
        self.maintain_foreground(window)
        if getattr(self,'collection',None) is not None:
            self.daily_step(state,window)
            return state,window
        if self.task.get('final_port'):
            # A card change and a completed task both require verified return.
            if (self.battle_key!=(state.get('session'),state.get('battle_seq')) or
                    time.monotonic()>=self.final_port_deadline):
                self.end_task('%s，回港超时或会话已变更' % self.tally())
            elif self.child is None and not self.task.get('return_started') and self.rebind(window):
                self.consume_stop_key()
                if self.task is not None:
                    self.task['return_started']=True
                    self.launch('final_port')
            return state,window
        if self.continuation is not None:
            try:
                outcome = self.continuation.poll(state, self.continuation_flow,
                                                 now=time.time(), monotonic=time.monotonic())
            except RuntimeError:
                outcome = 'session_changed'
            if outcome == 'waiting':
                return state, window
            self.note('continue_receipt', result=outcome, battle_seq=state.get('battle_seq'))
            self.continuation = self.continuation_flow = None
            if outcome not in ('shown_by_both','shown_by_task'):
                self.end_task('下一局未确认，已停止重复排队，请检查游戏状态')
                return state, window
            self.settle_until = self.next_launch = 0.
        in_battle = bool(state.get('in_battle'))
        if in_battle:
            key = (state.get('session'), state.get('battle_seq'))
            if key != self.battle_key:
                # A battle reached by our own queue run belongs to that run; takeovers are for
                # battles found already running (after a dead-ship exit, or after that run failed).
                self.battle_key = key
                self.note('battle_entered',battle_seq=key[1])
                self.takeovers = MAX_TAKEOVERS_PER_BATTLE if self.child_kind == 'next_battle' else 0
                self.settle_until = 0.0
        if self.child is not None or time.monotonic() < self.next_launch:
            return state, window
        if self.dead_exit is None and self.between_battles(state):
            return state, window
        if not self.rebind(window):
            # Bound only the initial port wait. A battle already in progress
            # must not be abandoned because focus takes time to recover.
            if not in_battle and self.task['completed']==self.task.get('resumed',0) and self.battle_key is None:
                if getattr(self,'binding_since',None) is None:
                    self.binding_since=time.monotonic()
                elif time.monotonic()-self.binding_since>=30:
                    reason=self.start_status.get('binding','unknown')
                    message='等待游戏前台超时' if reason=='waiting_for_foreground' else '无法绑定游戏窗口'
                    record(STATUS.parent.parent,'start_binding_timeout',reason,request=self.request_id)
                    self.start_problem=True
                    self.end_task(message+'，请检查启动日志')
            return state, window
        self.binding_since=None
        self.consume_stop_key()
        if self.task is None:return state,window
        if in_battle and self.dead_exit == self.battle_key:
            self.launch('dead_exit')
        elif in_battle:
            if self.takeovers < MAX_TAKEOVERS_PER_BATTLE:
                self.takeovers += 1
                self.launch('take_over')
        elif time.monotonic() >= self.settle_until:
            if self.dead_exit is not None and self.dead_exit == self.battle_key == (state.get('session'),state.get('battle_seq')):
                flow = PortFlow.installed(STATE.parent.parent/'TelemetryProbe')
                current = flow.read(terminal=True) if flow else None
                if (current and current[0].get('battle_serial')==self.battle_key[1]
                        and PortFlow.can_close_results(current[0],now=time.time(),build=flow.build)):
                    # Use the same confirmed return as a card change. It owns
                    # no enrollment. Only a fresh dock receipt can release
                    # the next duty step, even when a survey appears first.
                    self.return_before_reentry('verified_results_window')
                    return state,window
                if flow and review_results(current,serial=self.battle_key[1],now=time.time(),build=flow.build):
                    self.launch('results_exit')
                    return state,window
                if flow:
                    # A late result or survey can be the first heartbeat
                    # after quit. Clear it under the completed battle's
                    # serial before arming the next battle's capture.
                    self.return_before_reentry('post_battle_review')
                    return state,window
            self.dead_exit = None
            self.launch('next_battle')
        return state, window

    def card_status(self, state):
        if self.task is None:
            return self.result if self.result != '运行中' else '未开始'
        done = self.fought()
        course=getattr(self,'course',None)
        research=self.task.get('research_card')
        total = ('%d/%d' % (done, self.task['count']) if self.task['count'] and not research
                 else '%d 局' % (course.research['battles'] if course and course.research else done))
        guard = ' · 前台守护' if self.task['guard'] else ''
        if getattr(self,'collection',None) is not None:
            return '已完成 %s · %s' % (total, self.collection.status())
        if self.task.get('switch_port') and not research:
            return '已完成 %s · 回港切换至%s' % (total,self.next_label() or '下一项')
        if self.task.get('reentry_via_port'):
            return '已完成 %s · 正在回港继续值守%s' % (total,guard)
        if self.task.get('final_port'):
            return '已完成 %s · 正在返回港口%s' % (total,guard)
        if self.task.get('stop_after_battle'):
            return '已完成 %s · 本局后停止%s' % (total,guard)
        if self.resting():
            return '%s · %s' % (total,course.rest_label())
        if course and not research and course.due(self.task['completed']):
            return '研发任务 · 准备%s' % (((state or {}).get('research') or {}).get('phase') or '中')
        if self.continuation is not None:
            label = PortFlow.queue_label(STATE.parent.parent/'TelemetryProbe', state, duty_step=task_step(self.task))
            phase = '已请求继续，' + (label or '等待新对局确认')
        elif self.child_kind in ('dead_exit','results_exit'):
            phase = '正在处理战后页面'
        elif self.child_kind == 'take_over':
            phase = '接管当前战斗'
        elif self.child_kind == 'next_battle':
            over = self.__dict__.get('battle_key')
            phase = ('战斗中' if state and state.get('in_battle') else
                     '正在结算' if state and over and over==(state.get('session'),state.get('battle_seq')) and over not in self.counted else
                     PortFlow.queue_label(STATE.parent.parent/'TelemetryProbe', state, duty_step=task_step(self.task)) or '等待匹配确认')
        elif self.__dict__.get('start_status',{}).get('binding') in ('waiting_for_foreground','window_binding_mismatch','helper_failed','window_changed','receipt_mismatch'):
            phase='等待游戏回到前台' if self.start_status['binding']=='waiting_for_foreground' else '游戏窗口绑定失败，正在重试'
        elif self.failures and time.monotonic() < self.next_launch:
            phase = '异常，%d 秒后重试' % max(1, int(self.next_launch - time.monotonic()))
        elif state and state.get('in_battle'):
            phase = '等待本局结束'
        else:
            phase = '准备排队'
        if research:
            return '研发任务 · %s · %s' % (duty_label(task_step(self.task)).rsplit(' ',1)[0].split(' · ',1)[1],phase)
        if len(self.task.get('daily_plan',()))>1 or (task_step(self.task) or {}).get('mode')==2:
            return '%s · %s · %s' % (total,duty_label(task_step(self.task)),phase)
        return '已完成 %s · %s%s' % (total, phase, guard)

    def standing(self, state):
        """Progress of the saved plan, and whether it was finished."""
        if self.task is not None:
            return self.task['completed'], False
        try:
            cards=freeze_plan(dict(state,daily_plan=saved_cards(state)))
        except (ValueError,KeyError,TypeError):
            return 0, False
        return self.course.standing(cards,state.get('restart_token') or 0)

    def publish(self, state, window):
        text = self.card_status(state)
        card = dict(status=text, running=self.task is not None, start_problem=getattr(self,'start_problem',False),
                    completed=self.task['completed'] if self.task else getattr(self,'recovered_count',0), at=time.time())
        if state and window:
            card['session']=state.get('session')
        if state and window and state.get('control_mode')=='external':
            card.update(battle_seq=state.get('battle_seq'),
                        game_pid=window[1],daemon_pid=os.getpid(),
                        pending=self.pending_start is not None,
                        run_token=self.run_seen,halt_token=self.halt_seen)
        card_key=(text,card.get('session'),card['start_problem'])
        if 'game_pid' in card:
            card_key=(text,card['session'],card['battle_seq'],card['game_pid'],
                      card['pending'],card['run_token'],card['halt_token'])
        ticket=getattr(self,'dock_ticket',None)
        if (ticket and self.task and self.child_kind=='next_battle' and self.join and state and window
                and (not self.join[2].submitted or time.monotonic()-self.join[2].submitted<2.)
                and self.join[:2]==(state.get('session'),state.get('battle_seq'))
                and state.get('in_battle') is False and not self.task.get('stop_after_battle')
                and not self.stop_keys.signal.is_set()):
            card['dock_start']=dict(ticket=ticket,serial=self.join[1],run=self.run_seen,
                                    halt=self.halt_seen,step=task_step(self.task))
        card_key += (ticket if 'dock_start' in card else None,)
        course=getattr(self,'course',None)
        if state:
            if course is None:self.course=course=Course()
            pace=state.get('pace') or {}
            done,finished=self.standing(state)
            card['duty']=course.report(pace,running=self.task is not None,done=done,finished=finished)
            if self.task is None and done and not finished:
                card['completed']=done
            lease=course.lease(self.run_seen,self.halt_seen) if self.task and not self.task.get('reentry_via_port') else None
            if lease:card['research']=lease
            if self.resting():card['idle_turn']=course.idle_turn
            card_key+=(json.dumps(card['duty'],sort_keys=True),card['completed'],card.get('idle_turn'),
                       (lease or {}).get('ticket'),(lease or {}).get('stage'))
            if lease and lease['stage']=='prepare':
                card_key+=(int(card['at']),)  # the mod acts only on a card of the last seconds
        visit = getattr(self,'collection',None)
        if self.task and visit is not None:
            if visit.lease and not self.stop_keys.signal.is_set():
                card['daily_collection']=visit.lease
            # Renew a short lease at the existing 2 Hz heartbeat, never
            # carry an outstanding native action over a task boundary.
            card_key += ('daily',card['at'])
        if state and window and (card_key != self.last_card or time.monotonic() - self.card_written > 2):
            try:
                write_json(CARD, card, ascii_only=True)  # decoded by the client's Python 2
                self.card_written, self.last_card = time.monotonic(), card_key
            except OSError as exc:
                self.transition('card_write', 'failed', reason=repr(exc))
            else:
                if getattr(self,'start_status',{}).get('card_write') == 'failed':
                    self.trace('card_reconnected')
                    self.start_status.pop('card_write')
        status = dict(version=installed_version(ROOT), daemon_pid=os.getpid(), card=text, task=self.task, result=self.result, mod_state=state,
                      game_window=int(window[0]) if window else None, run=self.child_kind,
                      run_pid=self.child.pid if self.child else None, consecutive_failures=self.failures,
                      focus_restores=self.focus_restores, focus_attempts=self.focus_attempts, events=self.events)
        if status != self.last_status:
            # A reader can briefly deny replacement on Windows. The next
            # loop publishes its newest state; never repeat a task step here.
            try:
                write_json(STATUS, dict(status, updated=now_iso()))
            except PermissionError as error:
                now = time.monotonic()
                if now >= getattr(self, 'next_status_warning', 0.):
                    self.next_status_warning = now + 30.
                    self.note('status_busy', winerror=getattr(error, 'winerror', None))
                return
            self.last_status = status

    def run(self):
        self.note('daemon_start', state_file=str(STATE), operator_input=self.operator_error or 'hooked')
        self.course = Course(STATUS.with_name('duty-progress.json'))
        shutdown = ROOT/'output/installer-stop.json'
        while True:
            try:
                if shutdown.exists():
                    request = read_json(shutdown) or {}
                    shutdown.unlink(missing_ok=True)
                    if (request.get('pid') == os.getpid() and self.task is None
                            and self.child is None and game_window() is None):
                        self.archiver.close()
                        return
                self.publish(*self.step())
                now = time.monotonic()
                idle = self.task is None and self.child is None and not self.pending_start
                if now >= getattr(self, 'next_pulse', 0) or idle != self.was_idle:
                    self.next_pulse, self.was_idle = now + 3, idle
                    try:
                        write_json(STATUS.with_name('service-pulse.json'),
                                   dict(pid=os.getpid(), mono=now, idle=idle))
                    except OSError as error:
                        self.transition('pulse', 'write_failed', reason=repr(error))
            except Exception as error:  # the daemon itself never exits on a step failure
                record(ROOT,'daemon_step_error',traceback.format_exc(),run=self.child_kind)
                self.note('daemon_step_error', error=repr(error),reason=type(error).__name__)
            try:
                self.wait_for_next_step()
            except Exception:
                record(ROOT,'focus_guard_error',traceback.format_exc(),run=self.child_kind)
                self.stop_keys.signal.wait(.5)


if __name__ == '__main__':
    from wows_autopilot.service_guard import own_children
    own_children()
    daemon=Daemon()
    try:
        daemon.run()
    finally:
        daemon.close_contacts()
