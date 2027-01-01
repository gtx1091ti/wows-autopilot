"""A client binding is data only. It can never choose an executable, script or duty ship."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import json
import os
import re
import uuid

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_BUILD = '13699633'
FORMAT = 1
MARKER = 'assets/fleet/local-contact.json'
ACTIVE = 'output/client-profile.json'
LOCAL = 'output/client-data'


def checksum(path):
    with Path(path).open('rb') as stream:
        import hashlib
        return hashlib.file_digest(stream,'sha256').hexdigest()


def atomic(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name('.'+uuid.uuid4().hex+'.tmp')
    try:
        with tmp.open('xb') as f:
            f.write(json.dumps(value, ensure_ascii=False, sort_keys=True,
                               separators=(',',':'),allow_nan=False).encode('utf8'))
        os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)


def local_required(root=ROOT):
    return (Path(root)/MARKER).is_file()


def digest(value):
    return isinstance(value,str) and re.fullmatch('[a-f0-9]{64}',value) is not None


def local_path(root, *segments):
    root = Path(root).resolve()
    path = root/LOCAL
    for part in segments:
        if not re.fullmatch('[a-zA-Z0-9_-]+(?:[.][a-zA-Z0-9_-]+)*',part):
            raise ValueError('invalid client-data path')
        path /= part
    if path.resolve()!=path or not path.is_relative_to(root):
        raise ValueError('unexpected linked client-data path')
    return path


def read_profile(root=ROOT, *, required=False):
    root = Path(root).resolve()
    path = root/ACTIVE
    if not path.is_file() and not required:
        return None
    if path.resolve()!=path:
        raise ValueError('linked activation record')
    data = json.loads(path.read_bytes())
    if (data.get('format')!=FORMAT or data.get('schema_build')!=SCHEMA_BUILD
            or not isinstance(data.get('build'),str)
            or not re.fullmatch('[1-9][0-9]{5,9}',data['build'])
            or int(data['build'])<int(SCHEMA_BUILD)
            or not all(digest(data.get(k)) for k in ('stamp','source','revision','proof'))
            or data.get('recipe')!=checksum(root/MARKER)):
        raise ValueError('unverified or outdated client revision')
    report = local_path(root,'revisions',data['revision'],'verified.json')
    if checksum(report)!=data['proof']:
        raise ValueError('client verification receipt changed')
    proof = json.loads(report.read_bytes())
    if proof.get('identity')!={k:v for k,v in data.items() if k!='proof'}:
        raise ValueError('client revision belongs to another installation')
    return data


@lru_cache(maxsize=1)
def active():
    # The installer switches a profile only while the solver is stopped.
    return read_profile(ROOT)


def build():
    return (active() or {}).get('build',SCHEMA_BUILD)


def data_root(root=ROOT):
    root=Path(root)
    info=active() if root==ROOT else None
    if info and info['build']!=SCHEMA_BUILD:
        return local_path(root,'revisions',info['revision'])
    return root


def profile_root(root=ROOT):
    info=read_profile(root,required=True)
    return local_path(root,'revisions',info['revision'])


def verify_files(root=ROOT):
    target=profile_root(root)
    proof=json.loads((target/'verified.json').read_bytes())
    for name,expected in proof['files'].items():
        path=target/name
        if (not path.is_relative_to(target) or path.resolve()!=path or
                not digest(expected) or checksum(path)!=expected):
            raise ValueError('client asset has changed: '+name)
    return proof


def calibrated(observed, reference=SCHEMA_BUILD):
    """A live receipt must come from the active client. The calibration keeps its original identity."""
    info=active()
    if info:
        return observed==info['build'] and reference==info['schema_build']
    return observed==reference


def fleet_asset(name,root=ROOT):
    return data_root(root)/'assets/fleet'/name


def index_path(root=ROOT):
    return data_root(root)/'assets/parameters'/build()/'ship-index.json'
