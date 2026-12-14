"""Second pass for sealed v2 streams. Never touches open trials or older matches."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event

from .replay_retention import CAPTURE
from .sandbox_replay_codec import ARCHIVE_LEVEL, ZSTD_SUFFIX, _chunks


class Cancelled(Exception):
    pass


def _hash(path, checkpoint):
    digest = hashlib.sha256()
    with path.open('rb') as source:
        while True:
            checkpoint()
            data = source.read(256 * 1024)
            if not data:
                return digest.hexdigest()
            digest.update(data)


def repack(path, sealed_sha256, checkpoint=lambda: None):
    """Replace only this sealed stream, and only with a smaller, verified one."""
    import zstandard as zstd
    path = Path(path)
    if path.is_symlink() or not path.is_file() or not path.name.endswith(ZSTD_SUFFIX):
        raise ValueError('expected a regular zstd replay')
    if _hash(path, checkpoint) != sealed_sha256:
        raise ValueError('replay changed before packing')
    original = hashlib.sha256()
    check = hashlib.sha256()
    part = None
    try:
        # One thread, bounded memory, no full decoded battle retained.
        compressor = zstd.ZstdCompressor(level=ARCHIVE_LEVEL, write_checksum=True).compressobj()
        with NamedTemporaryFile(dir=path.parent, suffix='.repack', delete=False) as output:
            part = Path(output.name)
            with path.open('rb') as source:
                for block in _chunks(source, strict=True):
                    original.update(block)
                    for start in range(0, len(block), 131072):
                        checkpoint()
                        output.write(compressor.compress(block[start:start+131072]))
            output.write(compressor.flush())
            output.flush()
            os.fsync(output.fileno())
        del compressor
        with part.open('rb') as candidate:
            for block in _chunks(candidate, strict=True):
                checkpoint()
                check.update(block)
        if original.digest() != check.digest():
            raise ValueError('repacked replay data mismatch')
        if part.stat().st_size >= path.stat().st_size:
            return False
        if path.is_symlink() or _hash(path, checkpoint) != sealed_sha256:
            raise ValueError('replay changed during packing')
        os.replace(part, path)
        return True
    finally:
        if part is not None:
            part.unlink(missing_ok=True)


def _low_priority():
    if os.name == 'nt':
        import ctypes as c
        api = c.WinDLL('kernel32')
        api.GetCurrentThread.restype = c.c_void_p
        api.SetThreadPriority.argtypes = (c.c_void_p, c.c_int)
        api.SetThreadPriority(api.GetCurrentThread(), 0x10000)  # THREAD_MODE_BACKGROUND_BEGIN


class ReplayFinalizer:
    """One low-priority worker per daemon. Pause before the next live match."""
    def __init__(self, store, error):
        self.store = store
        self.error = error
        self.idle = Event()
        self.idle.set()
        self.stop = Event()
        self.pool = ThreadPoolExecutor(max_workers=1, initializer=_low_priority,
                                       thread_name_prefix='replay-archive')

    def in_battle(self, active):
        if active:
            self.idle.clear()
        else:
            self.idle.set()

    def checkpoint(self):
        self.idle.wait()
        if self.stop.is_set():
            raise Cancelled()

    def submit(self, capture, digest):
        if self.store is None or not CAPTURE.fullmatch(capture):
            return
        return self.pool.submit(self._run, self.store/(capture+ZSTD_SUFFIX), digest)

    def _run(self, path, digest):
        try:
            self.checkpoint()
            return repack(path, digest, self.checkpoint)
        except Cancelled:
            return False
        except Exception as exc:
            self.error(path.name, str(exc))
            return False

    def close(self):
        self.stop.set()
        self.idle.set()
        self.pool.shutdown(wait=True, cancel_futures=True)
