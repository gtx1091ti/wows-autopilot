"""Optional build-bound extension of the user's local daily containers page."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import key_settings

PAGE = 'gui/gameface/build/barge/index.js'
RECEIPT = 'PnFMods/AutoTask/container-support.json'
ORIGINAL = '4b911d295b8ca1da38a60b60b7b54907ab8b23156e849a5e704d4e408f3a4e8b'
LIMIT = 3 * 1024 * 1024


def fingerprint(data):
    return hashlib.sha256(data).hexdigest()


def page_files(base, source):
    """Ship only our code. A changed page disables collection, not task startup."""
    base, source = Path(base), Path(source)
    if not (base.parent/'idx/gui.idx').is_file():
        return {}
    def disabled(reason):
        return {RECEIPT:json.dumps(dict(schema=1, available=False, reason=reason)).encode('ascii')}

    try:
        raw = key_settings.resources(base.parent, 'gui', {PAGE})[PAGE]
    except (KeyError, OSError, ValueError):
        return disabled('original_unavailable')
    if fingerprint(raw) != ORIGINAL:
        return disabled('unsupported_page')
    target, receipt = base/PAGE, base/RECEIPT
    generated = raw + b'\n' + source.read_bytes()
    if not target.resolve().is_relative_to(base.resolve()) or not receipt.resolve().is_relative_to(base.resolve()):
        return disabled('page_path')
    if target.exists():
        if not target.is_file() or target.stat().st_size > LIMIT:
            return disabled('foreign_page')
        existing = target.read_bytes()
        if existing != generated and existing != raw:
            # Update an older version only with the exact on-disk receipt.
            try:
                old = json.loads(receipt.read_bytes()) if receipt.stat().st_size <= 1024 else None
            except (OSError, ValueError):
                old = None
            if not (isinstance(old, dict) and old.get('schema') == 1 and old.get('available') is True
                    and existing.startswith(raw + b'\n') and old.get('sha256') == fingerprint(existing)):
                return disabled('foreign_page')
    return {PAGE: generated, RECEIPT: json.dumps(dict(schema=1, available=True,
            sha256=fingerprint(generated)), separators=(',', ':')).encode('ascii')}
