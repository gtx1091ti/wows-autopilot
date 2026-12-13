"""Lossless Windows archive compression, transparent to existing replay readers.

Run after writers have closed. Never called from the real-time control loop.
Paths, logical bytes, timestamps and seek offsets remain unchanged. Copying an
archive to a different filesystem can expand it to its original logical size.
"""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time

MIN_BYTES = 64 * 1024
EXTENSIONS = {'.jsonl', '.json', '.bin', '.f32', '.log', '.txt', '.csv'}


def digest(path):
    with Path(path).open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def allocated_bytes(path):
    """Actual compressed allocation reported by Windows, including WOF files."""
    if os.name != 'nt':
        raise OSError('transparent archive compression requires Windows')
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    query = kernel.GetCompressedFileSizeW
    query.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_ulong)]
    query.restype = ctypes.c_ulong
    high = ctypes.c_ulong()
    ctypes.set_last_error(0)
    low = query(str(Path(path).resolve()), ctypes.byref(high))
    if low == 0xffffffff and ctypes.get_last_error():
        raise ctypes.WinError(ctypes.get_last_error())
    return (high.value << 32) | low


def compress_file(path):
    path = Path(path).resolve(strict=True)
    before_stat = path.stat()
    before = allocated_bytes(path)
    original_hash = digest(path)
    if (path.stat().st_size, path.stat().st_mtime_ns) != (before_stat.st_size, before_stat.st_mtime_ns):
        raise OSError('file is still changing: ' + str(path))
    result = subprocess.run(['compact.exe', '/C', '/EXE:LZX', str(path)],
                            capture_output=True, timeout=120, creationflags=0x08000000)
    # Verify even if compact reported an error. No replacement/deletion or
    # application-level decompression is involved.
    after_stat = path.stat()
    verified = digest(path) == original_hash
    if not verified or (after_stat.st_size, after_stat.st_mtime_ns) != (before_stat.st_size, before_stat.st_mtime_ns):
        raise OSError('archive changed during compression: ' + str(path))
    if result.returncode:
        raise OSError('compact failed with code %s: %s' %
                      (result.returncode, result.stdout.decode(errors='replace')[-1000:]))
    return {'logical_bytes': before_stat.st_size, 'before_bytes': before,
            'after_bytes': allocated_bytes(path), 'sha256': original_hash,
            'content_and_mtime_verified': True}


def compress_tree(root, *, minimum_age_seconds=60, progress=None):
    root = Path(root).resolve(strict=True)
    report = {'schema': 1, 'method': 'windows-transparent-lzx', 'root': str(root),
              'files': {}, 'errors': {}, 'skipped_files': 0,
              'logical_bytes': 0, 'before_bytes': 0, 'after_bytes': 0}
    for directory, dirs, names in os.walk(root, followlinks=False):
        # Never walk a junction into unrelated data. WOF compressed *files*
        # are reparse points too, so do not reject files just for that flag.
        dirs[:] = [d for d in dirs if not (Path(directory)/d).is_junction()
                   and not (Path(directory)/d).is_symlink()]
        for name in sorted(names):
            path = Path(directory)/name
            if path.is_symlink() or not path.resolve().is_relative_to(root):
                report['skipped_files'] += 1
                continue
            stat = path.stat()
            if (path.suffix.lower() not in EXTENSIONS or stat.st_size < MIN_BYTES or
                    time.time() - stat.st_mtime < minimum_age_seconds):
                report['skipped_files'] += 1
                continue
            relative = path.relative_to(root).as_posix()
            try:
                item = compress_file(path)
                report['files'][relative] = item
                for key in ('logical_bytes', 'before_bytes', 'after_bytes'):
                    report[key] += item[key]
            except (OSError, subprocess.SubprocessError) as error:
                report['errors'][relative] = str(error)
            if progress:
                progress(relative, report)
    report['saved_bytes'] = report['before_bytes'] - report['after_bytes']
    report['verified_files'] = len(report['files'])
    return report


def compress_finished_battle(folder, probe_source=None):
    """Post-finalization maintenance. Failure must never restart game control."""
    folder = Path(folder)
    report = compress_tree(folder, minimum_age_seconds=0)
    report['probe_originals'] = {}
    capture = folder.name
    if probe_source and re.fullmatch(r'[A-Za-z0-9_-]{1,80}', capture):
        source = Path(probe_source)
        status_path = source / ('journal-' + capture + '-status.json')
        try:
            status = json.loads(status_path.read_text(encoding='utf8'))
            if status.get('state') == 'closed' and (status.get('binding') or {}).get('capture_id') == capture:
                for stream in ('full', 'projection'):
                    path = source / ('journal-' + capture + '-' + stream + '.jsonl')
                    if path.is_file() and path.stat().st_size >= MIN_BYTES:
                        report['probe_originals'][stream] = compress_file(path)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            report['errors']['probe_originals'] = str(error)
    (folder/'storage-compression.json').write_text(json.dumps(report, indent=2), encoding='utf8')
    return report
