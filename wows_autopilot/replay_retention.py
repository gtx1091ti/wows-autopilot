"""Bounded post-run cleanup; never scan old matches for deletion."""
import json
import re
import stat
from pathlib import Path
from .battle_archive import digest
from .sandbox_replay_codec import REPLAY_NAMES, SUFFIXES, iter_frames

CAPTURE = re.compile(r'asymmetric-battle-\d{8}T\d{6,}Z')
REPLAY = REPLAY_NAMES[0]


def forget(path):
    try:
        path.unlink()
    except PermissionError:
        path.chmod(stat.S_IWRITE)
        path.unlink()


def snapshots(root):
    return {p.name for p in (root/'output/map-distance-fields/packed').glob('*.bin')}


def discard_cancelled_preflight(root, record):
    """Only the no-input case returned by cancel(), before any queue reservation."""
    capture=record.get('capture_id')
    if (not CAPTURE.fullmatch(capture or '') or record.get('state')!='cancelled_before_start'
            or record.get('native_inputs')!=0):
        return False
    trials=root/'evidence/telemetry/trials'
    folder=trials/capture
    allowed={'preflight-cancelled.json','previous-fields.json','previous-pause.json',
             'previous-paused-status.json','prebattle-timing.json'}
    if (not folder.is_dir() or folder.is_junction() or folder.is_symlink() or
            not folder.resolve().is_relative_to(root.resolve())):
        return False
    files=list(folder.iterdir())
    if any(p.name not in allowed or p.is_symlink() or not p.is_file() for p in files):
        return False
    marker=folder/'preflight-cancelled.json'
    if not marker.is_file() or json.loads(marker.read_bytes())!=record:
        return False
    for p in files:
        if p!=marker:forget(p)
    forget(marker)
    folder.rmdir()
    return True


def compact(root, probe, capture, existing_packed, *, published=None):
    if not CAPTURE.fullmatch(capture):
        raise ValueError('invalid capture identity')
    trials = (root/'evidence/telemetry/trials').resolve()
    folder = (trials/capture).resolve()
    if (folder.parent != trials or folder.name != capture or
            not trials.is_relative_to(root.resolve()) or (trials/capture).is_junction()):
        raise ValueError('invalid capture directory')
    candidates = [folder/name for name in REPLAY_NAMES if (folder/name).exists()]
    if len(candidates) != 1:
        raise ValueError('missing or ambiguous sandbox replay')
    replay = candidates[0]
    if replay.is_symlink() or not replay.is_file():
        raise ValueError('missing regular replay')
    # Require the sealed hash as well as a complete decode to EOF.
    manifest = json.loads((folder/'battle-archive-manifest.json').read_bytes())
    if manifest['capture_id'] != capture or manifest['files'][replay.name]['sha256'] != digest(replay):
        raise ValueError('replay does not match sealed capture')
    count = 0
    for f in iter_frames(replay,with_tracks=False,strict=True):
        if f.get('capture_id') != capture:
            raise ValueError('mixed replay identities')
        count += 1
    if not count:
        raise ValueError('empty replay')
    # Only remove source objects created for this run, never prune the whole store.
    objects = root/'evidence/source-objects'
    refs = set()
    for name,meta in manifest['files'].items():
        if name.startswith(('source-snapshot/','installed-probe/')):
            h = meta['sha256']
            if re.fullmatch('[0-9a-f]{64}',h):
                refs.add(objects/h[:2]/h)
    paths = list(folder.rglob('*'))
    if any(path.is_symlink() or path.is_junction() or not path.resolve().is_relative_to(folder)
           for path in paths):
        raise ValueError('capture contains external paths')
    extras = [path for path in paths if path.is_file() and
              path.relative_to(folder).as_posix() not in manifest['files'] and
              path.name not in ('battle-archive-manifest.json','storage-compression.json')]
    if extras:
        raise ValueError('unrecognized file added after archive seal')
    from .runtime_paths import replay_directory
    store = replay_directory()
    if store is not None:
        store.mkdir(parents=True, exist_ok=True)
        suffix = replay.name[len('battle-sandbox'):]
        permanent = store / (capture + suffix)
        if any((store/(capture+s)).exists() for s in SUFFIXES if s!=suffix):
            raise FileExistsError('another encoding of this capture already exists')
        if permanent.is_symlink():
            raise FileExistsError(permanent)
        # Publish a complete file before retiring the working copy. Both the
        # portable package and the game replay directory normally share NTFS.
        import os
        try:
            os.link(replay, permanent)
        except FileExistsError:
            if digest(permanent)!=manifest['files'][replay.name]['sha256']:
                raise FileExistsError(permanent)
        except OSError:
            import shutil
            import tempfile
            with tempfile.NamedTemporaryFile(dir=store,delete=False) as tmp:
                part=Path(tmp.name)
            try:
                shutil.copyfile(replay,part)
                if digest(part)!=manifest['files'][replay.name]['sha256']:
                    raise ValueError('replay copy changed')
                part.rename(permanent)
            finally:
                part.unlink(missing_ok=True)
    status = probe/f'journal-{capture}-status.json'
    journals = [probe/f'journal-{capture}-{suffix}' for suffix in ('full.jsonl','projection.jsonl')]
    journals.append(probe/f'terminal-journal-{capture}.jsonl')
    if status.exists():
        doc = json.loads(status.read_bytes())
        if doc.get('state') != 'closed' or doc.get('binding',{}).get('initial_capture_limits',{}).get('id')!=capture:
            raise ValueError('capture journal not closed or not owned')
        for path in [*journals,status]:
            if path.is_file() and not path.is_symlink():
                forget(path)
    elif any(path.exists() for path in journals):
        raise ValueError('journal has no proof of closure')
    for path in sorted(paths,key=lambda p:len(p.parts),reverse=True):
        if path != replay:
            if path.is_dir():path.rmdir()
            else:forget(path)
    for path in refs:
        if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(objects.resolve()):
            if path.stat().st_nlink==1:
                forget(path)
                if not any(path.parent.iterdir()):path.parent.rmdir()
    packed = root/'output/map-distance-fields/packed'
    for name in snapshots(root)-existing_packed:
        path=packed/name
        if re.fullmatch(r'[0-9a-f]{64}\.bin',name) and not path.is_symlink() and digest(path)==path.stem:
            path.unlink()
    if store is not None:
        replay.unlink()
        folder.rmdir()
        if published is not None and replay.name == REPLAY:
            published.update(replay_capture=capture, replay_sha256=manifest['files'][replay.name]['sha256'])
    return count
