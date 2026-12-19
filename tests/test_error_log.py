import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from wows_autopilot import error_log as log


class ErrorLogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root/'output'/log.NAME
        (self.root/'version.txt').write_text('1.0.4')

    def test_trace_is_bounded_and_separate_from_failures(self):
        with patch.object(log,'START_LIMIT',512):
            for i in range(20):
                self.assertTrue(log.startup(self.root,'port',detail='user X',seq=i))
        trace=self.path.with_name('auto-task-start.log')
        self.assertLessEqual(trace.stat().st_size,512)
        self.assertTrue(trace.with_suffix('.log.1').exists())
        self.assertEqual(json.loads(trace.read_text(encoding='utf8').splitlines()[-1])['seq'],19)
        self.assertFalse(self.path.exists())
        self.assertFalse(log.startup(self.root,'port',detail='x'*5000))

    def test_rotation_is_by_complete_event_and_survives_reopen(self):
        with patch.object(log,'LIMIT',700):
            for i in range(10):
                self.assertTrue(log.record(self.root,'test',str(i)*200))
                self.assertLessEqual(self.path.stat().st_size,700)
        data=self.path.read_bytes()
        self.assertTrue(data.startswith(log.MARK))
        self.assertEqual(data.count(log.MARK),2)
        self.assertIn(b'8'*200,data)
        self.assertIn(b'9'*200,data)
        self.assertNotIn(b'7'*10,data)
        self.assertEqual([self.path],list(self.path.parent.iterdir()))

    def test_oversized_and_unwritable(self):
        with patch.object(log,'LIMIT',512):
            self.assertTrue(log.record(self.root,'oversized','错误'*500+'结尾'))
        old=self.path.read_bytes()
        self.assertLessEqual(len(old),512)
        self.assertIn('omitted',old.decode())
        self.assertIn('结尾',old.decode())
        with patch.object(log.os,'replace',side_effect=PermissionError):
            self.assertFalse(log.record(self.root,'test','lost'))
        self.assertEqual(old,self.path.read_bytes())
        self.assertEqual([self.path],list(self.path.parent.iterdir()))

    def test_masks_common_secrets_and_windows_profile(self):
        log.record(self.root,'test',r'C:\Users\example\game\a.py'+'\nAuthorization: Bearer secret\n?token=xyz&k=2')
        text=self.path.read_text(encoding='utf8')
        for s in ('example','secret','xyz'):
            self.assertNotIn(s,text)
        self.assertIn('a.py',text)

    @unittest.skipUnless(os.name=='nt','Windows daemon')
    def test_vision_failure_saved_before_cleanup(self):
        from tools import auto_task_daemon as daemon
        runner=daemon.Daemon.__new__(daemon.Daemon)
        runner.child=Mock(pid=123)
        runner.child.poll.return_value=1
        runner.child_kind='next_battle'
        runner.stop_sent=runner.task=None
        runner.failures=0
        runner.child_log=self.root/'child.log'
        runner.note=Mock()
        text='[port] initialize RapidOCR\nTraceback\n'+'数据'*500+'\n3221225477 (0xC0000005)'
        runner.child_log.write_bytes(text.encode())
        with patch.object(daemon,'ROOT',self.root),patch.object(daemon,'STOP',self.root/'stop'):
            runner.reap(None)
        self.assertFalse(runner.child_log.exists())
        self.assertIn(text,self.path.read_text(encoding='utf8'))
        self.assertEqual(len(runner.note.call_args.kwargs['tail']),300)

    @unittest.skipUnless(os.name=='nt','Windows service')
    def test_service_failure_persists_across_restart(self):
        import portable_service
        def fail(*args,**kw):
            kw['stdout'].write(b'Service traceback')
            return 1
        with patch.object(portable_service,'ROOT',self.root),patch.object(portable_service.subprocess,'call',side_effect=fail) as call:
            self.assertEqual(portable_service.start(),1)
            call.side_effect=None
            call.return_value=0
            self.assertEqual(portable_service.start(),0)
        self.assertIn(b'Service traceback',self.path.read_bytes())
