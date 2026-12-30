"""Cooperative focus handoff between the resident task and short-lived menu owners.

Only the resident daemon activates a window. A menu must release held input,
wait for the verified game and inspect the current screen again. A posted
press is never replayed on focus recovery.
"""
import json
import os
from pathlib import Path
import time

from .windows_input import ForegroundUnavailable, MenuInput, ViewportChanged
from .duty_handoff import DutyHandoff


class MenuFocus:
    def __init__(self, root, source, *, clock=time.monotonic, wall=time.time, pause=time.sleep):
        self.stop = Path(root)/'output/auto-task-stop.json'
        self.state = Path(source).parent/'AutoTask/auto-task.json'
        self.owner = os.environ.get('WOWS_FOCUS_SESSION') if os.environ.get('WOWS_AUTO_TASK')=='1' else None
        self.clock, self.wall, self.pause = clock, wall, pause

    def require_task(self):
        if self.stop.exists():
            raise RuntimeError('auto task stop requested')
        try:
            data = json.loads(self.state.read_bytes())
        except (OSError, ValueError):
            # The in-game bridge publishes in place. Never authorize a
            # continuation using the previous heartbeat.
            return False
        if (not isinstance(data,dict) or data.get('session')!=self.owner
                or data.get('guard') is not True or data.get('schema')!=3
                or type(data.get('at')) not in (float,int) or not -1<=self.wall()-data['at']<=10
                or str(data.get('halt_token'))!=os.environ.get('WOWS_FOCUS_HALT')
                or str(data.get('run_token'))!=os.environ.get('WOWS_FOCUS_RUN')):
            raise RuntimeError('task ownership or focus guard changed')
        return True

    def wait(self, check, lost, *, deadline=None):
        if not self.owner or not isinstance(lost,ForegroundUnavailable):
            raise lost
        start = self.clock()
        # Existing stage deadlines are absolute. Repeated focus losses
        # cannot restart the queue, return or continuation timeout.
        end = deadline if deadline is not None else start+30.
        consecutive = 0
        while self.clock()<end:
            self.pause(.05)
            if not self.require_task():
                consecutive = 0
                continue
            try:
                check()
            except ForegroundUnavailable:
                consecutive = 0
                continue
            consecutive += 1
            if consecutive>=2:
                print(json.dumps(dict(kind='menu_focus_resumed',
                    waited_ms=round(1000*(self.clock()-start),1))),flush=True)
                return
        raise RuntimeError('timed out waiting for verified foreground') from lost


class DutyMenuInput(MenuInput):
    def __init__(self, backend, focus, **kwargs):
        super().__init__(backend, **kwargs)
        self.focus = focus
        self.presses = 0
        self.handoff = DutyHandoff.attached()
        self.queue_press = False
        self.before_continuation = None
        self.click_origin = None

    def check(self):
        try:
            super().check()
        except ViewportChanged as change:
            # Menus acquire their own geometry on every observation. A
            # changed viewport invalidates the current button, even if the
            # HWND never lost foreground. Do not rebind inside a click.
            if (not self.lock.locked() and not self.held and self.focus.require_task()
                    and self.confirm_viewport(change.candidate)):
                print(json.dumps(dict(kind='menu_viewport_rebound',width=change.candidate.width,
                                      height=change.candidate.height,dpi=change.candidate.dpi)),flush=True)
            raise ForegroundUnavailable('menu viewport changed; discard button') from change
        if self.click_origin is not None and self.backend.menu_origin()!=self.click_origin:
            raise ForegroundUnavailable('game window moved during hover')

    def click(self, position, **kwargs):
        origin=getattr(self.backend,'menu_origin',None)
        self.click_origin=origin() if callable(origin) else None
        self.queue_press = self.before_continuation is not None or kwargs.get('reserve_press') is not None
        try:
            return super().click(position, **kwargs)
        finally:
            self.queue_press = False
            self.click_origin=None

    def post_continuation(self, point, check, reserve):
        # A reservation goes to the parent only at the final down attempt.
        self.before_continuation = reserve
        try:
            self.click(point, before_press=check)
        finally:
            self.before_continuation = None

    def _send_active(self, event, *values):
        if event=='mouse_down' and self.before_continuation is not None:
            self.before_continuation()
            self.before_continuation = None
        try:
            super()._send_active(event, *values)
        except ForegroundUnavailable as error:
            if event in ('key_down','mouse_down'):
                # A transport may already have inserted the down. Do not
                # infer non-delivery from a window switch during this call.
                raise RuntimeError('menu down transport outcome unknown') from error
            raise
        if event=='mouse_down' and self.queue_press and self.handoff is not None:
            self.handoff.mark_submitted()
        if event in ('key_down','mouse_down'):
            self.presses += 1
            self.click_origin=None

    def _action(self, function):
        before = self.presses
        try:
            super()._action(function)
        except ForegroundUnavailable as lost:
            if before==self.presses:
                raise
            # BoundedInput has already released the pressed key/button in
            # finally. Delivery succeeded; resume observation, not insertion.
            self.focus.wait(self.check, lost)


def menu_owner(backend, root, source):
    from .windows_input import MenuInput
    focus = MenuFocus(root, source)
    try:
        backend = backend.after_client_reload()
    except ForegroundUnavailable as lost:
        focus.wait(backend.after_client_reload, lost)
        backend = backend.after_client_reload()
    if focus.owner:
        backend.watch_viewport=True
        return backend,DutyMenuInput(backend,focus)
    return backend,MenuInput(backend)


def resume_menu(io, lost, *, remaining):
    if not isinstance(io, DutyMenuInput):
        raise lost
    io.focus.wait(io.check, lost, deadline=io.focus.clock()+max(0.,remaining))
