"""No live game, preload or network access required."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from tools import auto_task_daemon as daemon, serve_battle_status as board
from tests.test_sandbox_replay_codec import frames
from wows_autopilot.battle_archive import digest, finalize_archive
from wows_autopilot.replay_finalizer import ReplayFinalizer, repack
from wows_autopilot.replay_retention import compact, REPLAY
from wows_autopilot.sandbox_replay_codec import (
    iter_frames, iter_lines, SandboxReplayWriter, ReplayArchive, open_any, SUFFIXES,
)


class ArchivingTests(unittest.TestCase):
    capture='asymmetric-battle-20261214T133045443334Z'

    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.store=self.root/'replays'/'WoWSAutopilot'
        self.store.mkdir(parents=True)
        self.path=self.store/(self.capture+'.jsonl.zst')
        self.rows=[dict(row,capture_id=self.capture) for row in frames(64)]
        self.rows[8]['sandbox']['tracks']={}
        self.addCleanup(board.load_archive.cache_clear)

    def write(self,path):
        with SandboxReplayWriter(path) as w:
            for row in self.rows:
                w.write_frame(row)

    def test_both_formats_while_growing_and_random_access(self):
        with patch.dict(os.environ,WOWS_GAME_ROOT=str(self.root)):
            for suffix in SUFFIXES:
                path=self.store/(self.capture+suffix)
                with SandboxReplayWriter(path) as w:
                    for i,row in enumerate(self.rows):
                        w.write_frame(row)
                        if i in (0,3,12,37,64):
                            self.assertEqual(board.replay_path(self.capture),path)
                            archive=board.archive_for(path)
                            self.assertEqual(len(archive.timeline),i+1)
                            self.assertEqual(archive.frame(i),row)
                    with self.assertRaises(ValueError):list(iter_frames(path,strict=True))
                self.assertEqual(list(open_any(path)),self.rows)
                self.assertEqual(list(iter_frames(path,strict=True)),self.rows)
                path.unlink()

    def test_retention_daemon_and_archive_delivery(self):
        folder=self.root/'evidence/telemetry/trials'/self.capture
        folder.mkdir(parents=True)
        self.write(folder/REPLAY)
        sealed=digest(folder/REPLAY)
        finalize_archive(folder)
        data={}
        with patch.dict(os.environ,WOWS_GAME_ROOT=str(self.root)):
            count=compact(self.root,self.root/'probe',self.capture,set(),published=data)
        self.assertEqual(data,dict(replay_capture=self.capture,replay_sha256=sealed))
        self.assertEqual(count,len(self.rows))
        self.assertEqual(list(self.store.iterdir()),[self.path])
        before=list(iter_lines(self.path))
        worker=ReplayFinalizer(self.store,Mock())
        self.addCleanup(worker.close)
        worker.in_battle(True)
        instance=object.__new__(daemon.Daemon)
        instance.archiver=worker
        jobs=[]
        submit=worker.submit
        worker.submit=lambda *args:jobs.append(submit(*args))
        instance.schedule_replay(json.dumps(dict(verified_replay_frames=count,**data)))
        self.assertEqual(len(jobs),1)
        self.assertFalse(jobs[0].done())
        self.assertEqual(digest(self.path),sealed)
        worker.in_battle(False)
        self.assertTrue(jobs[0].result(timeout=10))
        worker.error.assert_not_called()
        self.assertNotEqual(digest(self.path),sealed)
        self.assertEqual(list(iter_lines(self.path,strict=True)),before)
        archive=ReplayArchive(self.path)
        self.assertEqual([archive.frame(i) for i in range(count)],self.rows)
        self.assertEqual(list(self.store.iterdir()),[self.path])

    def test_interruption_corruption_or_busy_destination_preserves_source(self):
        self.write(self.path)
        original=self.path.read_bytes()
        with self.assertRaises(ValueError):repack(self.path,'0'*64)
        with patch('wows_autopilot.replay_finalizer.os.replace',side_effect=PermissionError):
            with self.assertRaises(PermissionError):repack(self.path,digest(self.path))
        self.assertEqual(self.path.read_bytes(),original)
        for bad in (original[:-1],original+b'junk',original[:-1]+bytes([original[-1]^1])):
            self.path.write_bytes(bad)
            with self.assertRaises(ValueError):repack(self.path,digest(self.path))
            self.assertEqual(self.path.read_bytes(),bad)
            self.assertEqual(list(self.store.iterdir()),[self.path])

    def test_shutdown_cancels_paused_job(self):
        self.write(self.path)
        old=digest(self.path)
        worker=ReplayFinalizer(self.store,Mock())
        worker.in_battle(True)
        job=worker.submit(self.capture,old)
        worker.close()
        self.assertTrue(job.cancelled() or not job.result())
        self.assertEqual(digest(self.path),old)

    def test_legacy_capture_keeps_its_format(self):
        folder=self.root/'evidence/telemetry/trials'/self.capture
        folder.mkdir(parents=True)
        self.write(folder/'battle-sandbox.jsonl.gz')
        finalize_archive(folder)
        data={}
        with patch.dict(os.environ,WOWS_GAME_ROOT=str(self.root)):
            compact(self.root,self.root/'probe',self.capture,set(),published=data)
            path=board.replay_path(self.capture)
            self.assertEqual(path.suffix,'.gz')
            self.assertEqual(data,{})
            self.assertEqual(list(iter_frames(path)),self.rows)
