"""One real login through the daemon's session logic, with no matchmaking executable."""
from pathlib import Path
import sys
import time
import subprocess

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools import auto_task_daemon as daemon
from wows_autopilot.runtime_paths import probe_directory


class LoginPreview(daemon.Daemon):
    started=False
    result_code=None

    def launch(self, kind):
        if (self.started or kind!='next_battle' or not self.task or self.task['origin']!='login'
                or self.last_play_state.get('in_battle') is not False):
            raise RuntimeError('login preview allows only a single initial port preparation')
        self.started=True
        self.child_kind='preview'
        self.child=subprocess.Popen([str(daemon.VISION),'-B','-u',str(ROOT/'tools/queue_asymmetric_port.py'),
            '--preview','--source',str(probe_directory())],cwd=ROOT)
        self.note('preview_started',pid=self.child.pid)

    def reap(self,state):
        code=self.child.poll()
        if code is not None:
            self.child=self.child_kind=None
            self.result_code=code
            self.end_task('港口验证已结束' if not code else '港口验证未通过')
            daemon.STOP.unlink(missing_ok=True)

    def run(self):
        if daemon.game_window() or not (probe_directory()/'pause.json').is_file() or daemon.STOP.exists():
            raise RuntimeError('start the preview before the game, with a paused capture')
        deadline=time.monotonic()+240
        while time.monotonic()<deadline:
            state,window=self.step()
            self.publish(state,window)
            if self.result_code is not None:return self.result_code
            if self.started and self.task is None and self.child is None:return 1
            self.stop_keys.signal.wait(.3)
        self.end_task('预演超时')
        return 1


if __name__=='__main__':
    if not daemon.PYTHON.is_file():
        daemon.PYTHON=Path(sys.executable)
    raise SystemExit(LoginPreview().run())
