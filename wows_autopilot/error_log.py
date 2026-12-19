"""One bounded support file for the Windows service and task daemon."""
from datetime import datetime, timezone
import os
import json
from pathlib import Path
import re
import tempfile
import threading

START_LIMIT = 512 * 1024


def startup(root, stage, **fields):
    """Best-effort, bounded, one line per transition across the task processes."""
    try:
        path = root/'output/auto-task-start.log'
        path.parent.mkdir(exist_ok=True)
        version = root/'version.txt'
        item = dict(at=datetime.now(timezone.utc).isoformat(timespec='milliseconds'),
                    version=version.read_text(encoding='ascii').strip() if version.exists() else 'dev',
                    pid=os.getpid(), request=os.environ.get('WOWS_START_REQUEST',''), stage=stage)
        item.update({k:_clean(v) if isinstance(v,str) else v for k,v in fields.items()})
        raw = (json.dumps(item,ensure_ascii=False,default=str)+'\n').encode('utf8')
        if len(raw)>4096:
            return False
        with _lock:
            if path.exists() and path.stat().st_size + len(raw)>START_LIMIT:
                os.replace(path,path.with_suffix('.log.1'))
            with path.open('ab') as stream:
                stream.write(raw)
        return True
    except Exception:
        return False


LIMIT = 4 * 1024 * 1024
NAME = 'auto-task-errors.log'
MARK = b'===== WoWS Autopilot | '
_lock = threading.Lock()


def _clean(text):
    text = re.sub(r'(?i)\b([a-z]:[\\/]+Users[\\/]+)[^\\/\r\n]+', r'\1<user>', text)
    text = re.sub(r'(?im)\b(authorization|cookie|set-cookie)\s*:\s*[^\r\n]+', r'\1: <hidden>', text)
    return re.sub(r'''(?ix)(\b(?:access_token|refresh_token|token|password|api_key|signature|sig)
                  ["']?\s*[:=]\s*["']?)[^\s"'&,;]+''', r'\1<hidden>', text)


def _tail(path, limit):
    with path.open('rb') as stream:
        size = stream.seek(0, os.SEEK_END)
        stream.seek(max(0, size-limit))
        return stream.read(limit), size > limit


def record(root, event, message='', *, source=None, **context):
    """Log best effort. A disk error must not disrupt cleanup or retries."""
    try:
        with _lock:
            folder = root / 'output'
            folder.mkdir(exist_ok=True)
            path = folder / NAME
            version = root / 'version.txt'
            version = version.read_text(encoding='ascii').strip() if version.is_file() else 'dev'
            stamp = datetime.now(timezone.utc).isoformat(timespec='seconds')
            fields = ' '.join(f'{k}={v}' for k,v in context.items())
            header = MARK + _clean(f'{stamp} | {version} | {event} =====\n{fields}\n').encode('utf8','replace')
            clipped = False
            if source is not None:
                data, clipped = _tail(source, LIMIT)
                message += data.decode('utf8','replace')
            body = _clean(message).replace(MARK.decode(), '> WoWS Autopilot | ').encode('utf8','replace')
            if clipped or len(header)+len(body)+2 > LIMIT:
                header += b'[Oversized event: beginning omitted, most recent output follows]\n'
                room = LIMIT-len(header)-2
                if room <= 0:
                    return False
                body = body[-room:].decode('utf8','ignore').encode('utf8')
            entry = header + body + b'\n\n'
            old = _tail(path, LIMIT)[0] if path.exists() else b''
            if len(old)+len(entry)>LIMIT:
                start = old.find(b'\n'+MARK, len(old)+len(entry)-LIMIT-1)
                old = old[start+1:] if start >= 0 else b''
            with tempfile.NamedTemporaryFile(dir=folder,delete=False) as tmp:
                temp = Path(tmp.name)
                try:
                    tmp.write(old)
                    tmp.write(entry)
                    tmp.close()
                    os.replace(temp, path)
                finally:
                    tmp.close()
                    temp.unlink(missing_ok=True)
            return True
    except Exception:
        return False
