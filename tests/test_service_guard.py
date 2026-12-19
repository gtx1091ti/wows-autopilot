import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from wows_autopilot import service_guard as guard


class Recovery(unittest.TestCase):
    def test_backoff_and_clean_shutdown(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(subprocess, 'Popen') as start:
            root = Path(tmp)
            worker = guard.Worker('daemon', ['test'])
            start.side_effect = PermissionError()
            now = 0
            for delay in (2,5,10,30,60,60):
                self.assertTrue(worker.tick(root,now,0))
                now += delay
                self.assertEqual(worker.due,now)
                self.assertTrue(worker.tick(root,now-.1,0))
            self.assertEqual(start.call_count,6)
            start.side_effect = None
            start.return_value.pid=10
            worker.tick(root,now,0)
            start.return_value.poll.return_value=0
            self.assertFalse(worker.tick(root,now+1,0))

    @unittest.skipUnless(os.name=='nt','Windows')
    def test_real_crash_board_failure_and_no_orphan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Two nested jobs, like the installed supervisor and daemon.
            repo = str(Path(__file__).resolve().parents[1])
            worker = f"""
import sys, os, time, subprocess
sys.path.insert(0,{repo!r})
from pathlib import Path
from wows_autopilot.service_guard import own_children
own_children()
if Path('started').exists():
    Path('recovered').touch()
    sys.exit(0)
child=subprocess.Popen([sys.executable,'-c',"import time,pathlib;time.sleep(2);pathlib.Path('orphan').touch()"])
Path('started').touch()
os._exit(9)
"""
            parent = f"""
import sys
sys.path.insert(0,{repo!r})
from pathlib import Path
from wows_autopilot.service_guard import own_children,supervise
own_children()
supervise(Path.cwd(),[sys.executable,'-B','-c',{worker!r}],[sys.executable,'-c','raise SystemExit(1)'],0)
"""
            subprocess.run([sys.executable,'-B','-c',parent],cwd=root,check=True,timeout=18,
                           creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertTrue((root/'recovered').exists())
            self.assertFalse((root/'orphan').exists())
            log=(root/'output/auto-task-start.log').read_text()
            self.assertIn('worker_retry', log)
            self.assertIn('board', log)
