"""Lossless compact storage for battle sandbox replays (display evidence, never a control input).

The plain log repeats every ship's 90 s track in every frame and re-sends unchanged fields, so a
battle grows to ~450 MB.  Here each line stores only the fields that changed since the previous
frame; tracks are rebuilt from the per-frame ship positions with the recorder's own rule
(``BattleSandbox``: one point per fresh source frame, at most 180 per ship).  Whenever the rebuilt
track would differ from what was recorded, the recorded tracks are stored verbatim on that line,
so decoding is always exact.  Zstd and legacy gzip flush after every line: a crash
loses at most the line being written, and readers may decode a file that is still being written.

Line schema (compact JSON):
  {"k":1,"f":{...}}                full frame without tracks (first line and every KEY_INTERVAL)
  {"f":{...},"s":{...},"d":[..],"sd":[..]}  top-level / sandbox changes and deletions
  "t":<tracks>  verbatim tracks when the rebuild rule does not reproduce them
  "nt":1        the original frame had a sandbox without a tracks field
"""
from collections import deque
import gzip
import json
from pathlib import Path
import zlib

FORMAT = 'wows-sandbox-replay-v2'
TRACK_LIMIT = 180
KEY_INTERVAL = 240
SUFFIX = '.jsonl.gz'  # legacy conversions and their sealed manifests
ZSTD_SUFFIX = '.jsonl.zst'
SUFFIXES = (ZSTD_SUFFIX, SUFFIX)
REPLAY_NAMES = tuple('battle-sandbox' + suffix for suffix in SUFFIXES)
LIVE_LEVEL = 8
ARCHIVE_LEVEL = 19
_MISSING = object()


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def capture_replay(folder):
    """Locate the preferred v2 stream in an individual capture directory."""
    return next((Path(folder)/name for name in REPLAY_NAMES if (Path(folder)/name).is_file()),
                Path(folder)/REPLAY_NAMES[0])


class TrackRebuilder:
    """Mirror of BattleSandbox track bookkeeping, driven only by recorded frames."""
    def __init__(self):
        self.tracks = {}
        self.last_source = _MISSING
        self.limit = TRACK_LIMIT  # None = unbounded (some earlier recorders kept longer tracks)

    def advance(self, frame):
        sandbox = frame.get('sandbox')
        source = frame.get('source_frame')
        if isinstance(sandbox, dict) and source != self.last_source:
            for ship in sandbox.get('ships') or ():
                if isinstance(ship, dict) and 'id' in ship:
                    track = self.tracks.setdefault(str(ship['id']), deque(maxlen=self.limit))
                    track.append({'x': ship.get('x'), 'y': ship.get('y'), 'at': frame.get('game_clock')})
        if isinstance(sandbox, dict):
            self.last_source = source

    def snapshot(self):
        return {k: list(v) for k, v in self.tracks.items()}

    def reset_to(self, tracks, limit=_MISSING):
        if limit is not _MISSING:
            self.limit = limit
        self.tracks = {str(k): deque(v, maxlen=self.limit) for k, v in tracks.items()}

    def infer_limit(self, recorded):
        """Track cap that the recorder evidently used, learned from a mismatch."""
        longest = max((len(v) for v in recorded.values()), default=0)
        if self.limit is not None and longest > self.limit:
            return None
        if self.limit is None and any(len(v) > len(recorded.get(k, ())) for k, v in self.tracks.items()) and longest:
            return longest
        return self.limit


class SandboxReplayWriter:
    """Append-only v2 writer. The extension selects Zstd or legacy gzip."""
    def __init__(self, path, mode='x', *, recorder=None):
        if mode not in ('x', 'w'):
            raise ValueError('replay writer creates a new file')
        self.path = Path(path)
        self.recorder = recorder  # support metadata, written in key frames and when it changes
        if self.path.name.endswith(ZSTD_SUFFIX):
            import zstandard as zstd
            self.compressor = zstd.ZstdCompressor(level=LIVE_LEVEL, write_checksum=True).compressobj()
            self.block_flush = zstd.COMPRESSOBJ_FLUSH_BLOCK
            self.finish = zstd.COMPRESSOBJ_FLUSH_FINISH
        else:
            self.compressor = zlib.compressobj(6, zlib.DEFLATED, 31)
            self.block_flush, self.finish = zlib.Z_SYNC_FLUSH, zlib.Z_FINISH
        self.file = self.path.open(mode + 'b')
        self.previous = None
        self.count = 0
        self.tracks = TrackRebuilder()

    def write_frame(self, frame):
        # Never mutate the caller's state; normalise to plain JSON values (tracks kept by reference).
        sandbox = frame.get('sandbox')
        recorded = _MISSING
        if isinstance(sandbox, dict):
            sandbox = dict(sandbox)
            recorded = sandbox.pop('tracks', _MISSING)
            frame = dict(frame, sandbox=sandbox)
        if self.recorder is not None:
            frame = dict(frame, recorder=self.recorder)
        frame = json.loads(_dumps(frame))
        sandbox = frame.get('sandbox')
        if recorded is not _MISSING:
            recorded = {str(k): list(v) for k, v in recorded.items()}
        self.tracks.advance(frame)
        line = {}
        if self.previous is None or self.count % KEY_INTERVAL == 0:
            line['k'] = 1
            line['f'] = frame
        else:
            line.update(_diff(self.previous, frame))
        if isinstance(sandbox, dict):
            if recorded is _MISSING:
                line['nt'] = 1
            elif recorded != self.tracks.snapshot():
                line['t'] = recorded
                line['tl'] = self.tracks.infer_limit(recorded)
                self.tracks.reset_to(recorded, line['tl'])
        self.previous = frame
        self.count += 1
        data = self.compressor.compress((_dumps(line) + '\n').encode('utf-8'))
        data += self.compressor.flush(self.block_flush)
        self.file.write(data)
        self.file.flush()

    # file-like shim for callers that wrote JSON lines
    def write(self, text):
        for row in text.splitlines():
            if row.strip():
                self.write_frame(json.loads(row))

    def flush(self):
        self.file.flush()

    def close(self):
        if self.file.closed:
            return
        self.file.write(self.compressor.flush(self.finish))
        self.file.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def _diff(previous, frame):
    out = {}
    top = {k: v for k, v in frame.items() if k != 'sandbox' and previous.get(k, _MISSING) != v}
    if top:
        out['f'] = top
    gone = [k for k in previous if k not in frame]
    if gone:
        out['d'] = gone
    old_sb, new_sb = previous.get('sandbox', _MISSING), frame.get('sandbox', _MISSING)
    if isinstance(old_sb, dict) and isinstance(new_sb, dict):
        changed = {k: v for k, v in new_sb.items() if old_sb.get(k, _MISSING) != v}
        if changed:
            out['s'] = changed
        removed = [k for k in old_sb if k not in new_sb]
        if removed:
            out['sd'] = removed
    elif new_sb is not _MISSING and old_sb != new_sb:
        out.setdefault('f', {})['sandbox'] = new_sb
    return out


def _chunks(source, *, strict=False):
    """Auto-detect in-band, including a still-growing file and .partial copies."""
    header = source.read(4)
    if len(header) < 4:
        if strict:
            raise ValueError('incomplete replay header')
        return
    if header == b'\x28\xb5\x2f\xfd':
        import zstandard as zstd
        decoder = zstd.ZstdDecompressor(max_window_size=64 << 20).decompressobj()
        error = zstd.ZstdError
    elif header.startswith(b'\x1f\x8b'):
        decoder = zlib.decompressobj(31)
        error = zlib.error
    else:
        raise ValueError('unknown replay compression')
    chunk = header
    while chunk:
        try:
            data = decoder.decompress(chunk)
        except error as exc:
            raise ValueError('corrupt replay stream') from exc
        if data:
            yield data
        if decoder.eof:
            if strict and (decoder.unused_data or source.read(1)):
                raise ValueError('trailing replay data')
            return
        chunk = source.read(65536)
    if strict:
        raise ValueError('unsealed replay')


def iter_lines(path, *, strict=False):
    """Read complete lines while writing. Archival callers also require a valid trailer."""
    pending = b''
    with Path(path).open('rb') as source:
        for data in _chunks(source, strict=strict):
            *complete, pending = (pending + data).split(b'\n')
            for row in complete:
                if row.strip():
                    yield row
    if strict and pending:
        raise ValueError('unterminated replay line')


def iter_frames(path, *, with_tracks=True, strict=False):
    """Yield (frame, tracks_changed) exactly as recorded."""
    state = None
    rebuild = TrackRebuilder()
    for raw in iter_lines(path, strict=strict):
        line = json.loads(raw)
        if line.get('k'):
            state = line['f']
        else:
            if state is None:
                raise ValueError('replay stream does not start with a key frame')
            state = dict(state)
            for key in line.get('d', ()):
                state.pop(key, None)
            state.update(line.get('f', {}))
            if 's' in line or 'sd' in line:
                sandbox = dict(state['sandbox'])
                for key in line.get('sd', ()):
                    sandbox.pop(key, None)
                sandbox.update(line.get('s', {}))
                state['sandbox'] = sandbox
        rebuild.advance(state)
        if 't' in line:
            rebuild.reset_to(line['t'], line.get('tl', TRACK_LIMIT))
        frame = state
        if with_tracks and isinstance(state.get('sandbox'), dict) and not line.get('nt'):
            frame = dict(state)
            frame['sandbox'] = dict(state['sandbox'])
            frame['sandbox']['tracks'] = rebuild.snapshot()
        yield frame


def convert(source, target):
    """Plain JSONL -> v2; returns counts. Verification is a separate pass (verify_conversion)."""
    frames = 0
    with SandboxReplayWriter(target, 'x') as writer, Path(source).open('rb') as rows:
        for row in rows:
            if row.strip() and row.endswith(b'\n'):
                writer.write_frame(json.loads(row))
                frames += 1
    return frames


def verify_conversion(source, target):
    """Every original frame must decode to an equal value."""
    decoded = iter_frames(target)
    count = 0
    with Path(source).open('rb') as rows:
        for row in rows:
            if not (row.strip() and row.endswith(b'\n')):
                continue
            original = json.loads(row)
            other = next(decoded, _MISSING)
            if other is _MISSING or other != original:
                return {'equal': False, 'first_mismatch_frame': count}
            count += 1
    if next(decoded, _MISSING) is not _MISSING:
        return {'equal': False, 'extra_frames': True}
    return {'equal': True, 'frames': count}


def open_any(path):
    """Frames from either a v2 file or a plain JSONL log."""
    path = Path(path)
    if path.name.endswith(SUFFIXES):
        yield from iter_frames(path)
        return
    opener = gzip.open if path.suffix == '.gz' else open
    with opener(path, 'rb') as rows:
        for row in rows:
            if row.strip() and row.endswith(b'\n'):
                yield json.loads(row)


class ReplayArchive:
    """Random access over a v2 file: checkpoints every CHECKPOINT frames, deltas replayed forward.

    Also keeps every ship's observed positions (fresh frames) so tracks and last-known
    observations for any frame come from bisecting per-ship histories.
    """
    CHECKPOINT = 32

    def __init__(self, path):
        import bisect
        self._bisect = bisect
        self.path = Path(path)
        self.lines = []          # raw delta lines (bytes)
        self.checkpoints = {}    # index -> decoded frame state (no tracks)
        self.overrides = {}      # index -> verbatim tracks applied after that frame
        self.no_tracks = set()
        self.history = {}        # id -> ([index], [point]) for fresh observations
        self.sources = []
        state = None
        last_source = _MISSING
        for index, raw in enumerate(iter_lines(self.path)):
            line = json.loads(raw)
            state = _apply(state, line)
            self.lines.append(raw)
            if index % self.CHECKPOINT == 0:
                self.checkpoints[index] = state
            sandbox = state.get('sandbox')
            source = state.get('source_frame')
            self.sources.append(source)
            if isinstance(sandbox, dict) and source != last_source:
                for ship in sandbox.get('ships') or ():
                    if isinstance(ship, dict) and 'id' in ship:
                        indices, points = self.history.setdefault(str(ship['id']), ([], []))
                        indices.append(index)
                        points.append({'x': ship.get('x'), 'y': ship.get('y'), 'at': state.get('game_clock'),
                                       'heading': ship.get('heading'), 'alive': ship.get('alive'), 'kind': ship.get('kind')})
            if isinstance(sandbox, dict):
                last_source = source
            if 't' in line:
                self.overrides[index] = (line['t'], line.get('tl', TRACK_LIMIT))
            if line.get('nt'):
                self.no_tracks.add(index)

    def __len__(self):
        return len(self.lines)

    def state(self, index):
        base = index - index % self.CHECKPOINT
        state = self.checkpoints[base]
        for i in range(base + 1, index + 1):
            state = _apply(state, json.loads(self.lines[i]))
        return state

    def tracks(self, index):
        bases = [i for i in self.overrides if i <= index]
        start = max(bases) if bases else -1
        base, limit = self.overrides[start] if bases else ({}, TRACK_LIMIT)
        out = {str(k): list(v) for k, v in base.items()}
        for ident, (indices, points) in self.history.items():
            lo = self._bisect.bisect_right(indices, start)
            hi = self._bisect.bisect_right(indices, index)
            if hi > lo:
                first = lo if limit is None else max(lo, hi - limit)
                fresh = [{'x': p['x'], 'y': p['y'], 'at': p['at']} for p in points[first:hi]]
                merged = out.get(ident, []) + fresh
                out[ident] = merged if limit is None else merged[-limit:]
        return out

    def last_observation(self, ident, index):
        indices, points = self.history.get(str(ident), ((), ()))
        at = self._bisect.bisect_right(indices, index)
        return points[at - 1] if at else None

    def ever_dead(self, ident, index):
        indices, points = self.history.get(str(ident), ((), ()))
        at = self._bisect.bisect_right(indices, index)
        return any(p.get('alive') is False for p in points[:at])

    def frame(self, index):
        state = self.state(index)
        frame = dict(state)
        if isinstance(state.get('sandbox'), dict) and index not in self.no_tracks:
            frame['sandbox'] = dict(state['sandbox'])
            frame['sandbox']['tracks'] = self.tracks(index)
        return frame


def _apply(state, line):
    if line.get('k'):
        return line['f']
    if state is None:
        raise ValueError('replay stream does not start with a key frame')
    state = dict(state)
    for key in line.get('d', ()):
        state.pop(key, None)
    state.update(line.get('f', {}))
    if 's' in line or 'sd' in line:
        sandbox = dict(state['sandbox'])
        for key in line.get('sd', ()):
            sandbox.pop(key, None)
        sandbox.update(line.get('s', {}))
        state['sandbox'] = sandbox
    return state
