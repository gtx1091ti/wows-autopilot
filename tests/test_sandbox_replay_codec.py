import json
from pathlib import Path
import tempfile
import unittest

from wows_autopilot.sandbox_replay_codec import (SandboxReplayWriter, ReplayArchive, iter_frames, iter_lines,
                                                 convert, verify_conversion, KEY_INTERVAL)
from wows_autopilot.battle_archive import finalize_archive, verify_archive

ROOT = Path(__file__).resolve().parents[1]


def frames(count=300):
    tracks = {}
    rows = []
    for i in range(count):
        source = i // 2  # recorder writes some frames twice for one source frame
        ships = [{'id': str(k), 'x': .1 + k / 10 + i * 1e-4, 'y': .5, 'heading': float(i % 360), 'alive': True}
                 for k in range(3) if not (k == 2 and i > 200)]
        if i % 2 == 0:
            for s in ships:
                tracks.setdefault(s['id'], []).append({'x': s['x'], 'y': s['y'], 'at': 100. + source})
                tracks[s['id']] = tracks[s['id']][-180:]
        rows.append({'capture_id': 'c', 'source_frame': source, 'game_clock': 100. + source, 'state': 'running',
                     'operations': [{'kind': 'shot_input', 'number': i}] if i % 50 == 0 else [],
                     'sandbox': {'ships': ships, 'tracks': json.loads(json.dumps(tracks)), 'map': {'name': 'm'}}})
    rows.append({'capture_id': 'c', 'state': 'ended', 'completion': 'done'})
    return rows


class SandboxReplayCodecTests(unittest.TestCase):
    def roundtrip(self, rows):
        with tempfile.TemporaryDirectory(dir=ROOT/'output') as directory:
            path = Path(directory)/'r.jsonl.gz'
            with SandboxReplayWriter(path) as writer:
                for row in rows:
                    writer.write_frame(row)
            decoded = list(iter_frames(path))
            archive = ReplayArchive(path)
            random_access = [archive.frame(i) for i in range(len(archive))]
            overrides = sum(1 for line in iter_lines(path) if '"t":' in line.decode())
            return decoded, random_access, overrides

    def test_lossless_with_rebuilt_tracks_and_key_frames(self):
        rows = frames(KEY_INTERVAL + 60)
        decoded, random_access, overrides = self.roundtrip(rows)
        self.assertEqual(decoded, rows)
        self.assertEqual(random_access, rows)
        self.assertEqual(overrides, 0)

    def test_tracks_that_break_the_rule_are_stored_verbatim(self):
        rows = frames(40)
        rows[10]['sandbox']['tracks'] = {}  # e.g. recorder context reset
        for row in rows[11:-1]:
            row['sandbox']['tracks'] = {k: [p for p in v if p['at'] >= 105.] for k, v in row['sandbox']['tracks'].items()}
            row['sandbox']['tracks'] = {k: v for k, v in row['sandbox']['tracks'].items() if v}
        decoded, random_access, overrides = self.roundtrip(rows)
        self.assertEqual(decoded, rows)
        self.assertEqual(random_access, rows)
        self.assertGreater(overrides, 0)

    def test_recorder_with_a_different_track_limit_stays_lossless(self):
        for cap in (240, None):
            rows = frames(330)
            full = {}
            for row in rows[:-1]:
                if row['source_frame'] * 2 == rows.index(row):
                    for ship in row['sandbox']['ships']:
                        full.setdefault(ship['id'], []).append({'x': ship['x'], 'y': ship['y'], 'at': row['game_clock']})
                row['sandbox']['tracks'] = {k: (v if cap is None else v[-cap:]) for k, v in json.loads(json.dumps(full)).items()}
            decoded, random_access, overrides = self.roundtrip(rows)
            self.assertEqual(decoded, rows)
            self.assertEqual(random_access, rows)
            self.assertLessEqual(overrides, 3)

    def test_writer_never_mutates_caller_state(self):
        rows = frames(5)
        before = json.dumps(rows)
        self.roundtrip(rows)
        self.assertEqual(json.dumps(rows), before)

    def test_unfinished_stream_is_readable(self):
        rows = frames(30)
        with tempfile.TemporaryDirectory(dir=ROOT/'output') as directory:
            path = Path(directory)/'r.jsonl.gz'
            writer = SandboxReplayWriter(path)
            for row in rows[:20]:
                writer.write_frame(row)
            writer.file.flush()
            self.assertEqual(list(iter_frames(path)), rows[:20])  # still open, no gzip trailer
            writer.close()

    def test_archive_accepts_verified_conversion_and_rejects_tampering(self):
        from tools.compact_sandbox_replays import compact
        import os
        import time
        with tempfile.TemporaryDirectory(dir=ROOT/'output') as directory:
            folder = Path(directory)/'capture'
            folder.mkdir()
            plain = folder/'battle-sandbox.jsonl'
            plain.write_text(''.join(json.dumps(r) + '\n' for r in frames(60)), encoding='utf8')
            (folder/'other.json').write_text('{}', encoding='utf8')
            old = time.time() - 3600
            os.utime(plain, (old, old))
            finalize_archive(folder)
            result = compact(folder, remove=False)
            self.assertTrue(result['verified_equal'])
            report = verify_archive(folder)
            self.assertTrue(report['hashes_match'])
            self.assertEqual(report['unlisted_files'], [])
            result = compact(folder, remove=True)
            self.assertTrue(result['original_removed'])
            report = verify_archive(folder)
            self.assertTrue(report['hashes_match'])
            self.assertEqual(report['converted_lossless'], {'battle-sandbox.jsonl': 'battle-sandbox.jsonl.gz'})
            with (folder/'battle-sandbox.jsonl.gz').open('ab') as target:
                target.write(b'x')
            self.assertFalse(verify_archive(folder)['hashes_match'])

    def test_convert_and_verify_plain_log(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'output') as directory:
            source = Path(directory)/'a.jsonl'
            source.write_text(''.join(json.dumps(r) + '\n' for r in frames(50)), encoding='utf8')
            target = Path(directory)/'a.jsonl.gz'
            self.assertEqual(convert(source, target), 51)
            self.assertTrue(verify_conversion(source, target)['equal'])


if __name__ == '__main__':
    unittest.main()
