import json
import os
from pathlib import Path
import tempfile
import unittest

from wows_autopilot.archive_storage import compress_finished_battle, compress_tree, compress_file, allocated_bytes
from wows_autopilot.battle_archive import finalize_archive, verify_archive
from tools.serve_battle_status import frame_index


@unittest.skipUnless(os.name == 'nt', 'Windows transparent compression integration')
class ArchiveStorageTests(unittest.TestCase):
    def test_compressed_archive_keeps_hashes_and_random_replay_access(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]/'output') as temporary:
            folder = Path(temporary)/'trial'
            folder.mkdir()
            path = folder/'battle-sandbox.jsonl'
            rows = [json.dumps({'source_frame': i, 'payload': 'sample '*1000}).encode()+b'\n' for i in range(100)]
            path.write_bytes(b''.join(rows))
            finalize_archive(folder)
            report = compress_finished_battle(folder)
            self.assertFalse(report['errors'])
            self.assertGreater(report['saved_bytes'], path.stat().st_size*.5)
            self.assertTrue(verify_archive(folder)['hashes_match'])
            offsets, sequences = frame_index(path, path.stat().st_size, path.stat().st_mtime_ns)
            self.assertEqual(sequences, list(range(100)))
            with path.open('rb') as source:
                for i in (99, 0, 50, 12):
                    source.seek(offsets[i])
                    self.assertEqual(source.readline(), rows[i])
            # A later supplement/reopened log remains writable and compressible.
            with path.open('ab') as target:
                target.write(rows[0])
            self.assertEqual(path.read_bytes(), b''.join(rows)+rows[0])
            self.assertTrue(compress_file(path)['content_and_mtime_verified'])

    def test_young_files_and_open_probe_journals_are_skipped(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]/'output') as temporary:
            root = Path(temporary)
            folder = root/'trial'; folder.mkdir()
            source = root/'probe'; source.mkdir()
            path = folder/'frames.jsonl'; path.write_bytes(b'sample\n'*20000)
            self.assertEqual(compress_tree(folder)['verified_files'], 0)
            probe = source/'journal-trial-full.jsonl'; probe.write_bytes(path.read_bytes())
            status = source/'journal-trial-status.json'
            status.write_text(json.dumps({'state': 'open', 'binding': {'capture_id': 'trial'}}))
            before = allocated_bytes(probe)
            report = compress_finished_battle(folder, source)
            self.assertEqual(report['probe_originals'], {})
            self.assertEqual(allocated_bytes(probe), before)
            status.write_text(json.dumps({'state': 'closed', 'binding': {'capture_id': 'trial'}}))
            report = compress_finished_battle(folder, source)
            self.assertTrue(report['probe_originals']['full']['content_and_mtime_verified'])
            self.assertLess(allocated_bytes(probe), before)


if __name__ == '__main__':
    unittest.main()
