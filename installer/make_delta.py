"""Build one direct upgrade per supported base from two release ZIPs."""
import argparse
import hashlib
from pathlib import Path
import re
import zipfile


def inventory(package):
    rows = {}
    seen = set()
    for item in package.infolist():
        name = item.filename
        if name == 'Install.cmd':  # ZIP bootstrap, outside the installed directory
            continue
        if (not name.startswith('WoWSAutopilot/') or name.casefold() in seen
                or any(not p or p.endswith((' ', '.')) for p in name.split('/'))
                or any(c in name for c in '\\:\t\r\n')):
            raise ValueError('Invalid release member: '+name)
        seen.add(name.casefold())
        with package.open(item) as stream:
            rows[name] = hashlib.file_digest(stream, 'sha256').hexdigest()
    return rows


def version(package):
    value = package.read('WoWSAutopilot/version.txt').decode('ascii')
    if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+',value):
        raise ValueError('Invalid package version')
    return value


def build(previous, current, folder):
    with zipfile.ZipFile(current) as target:
        new = version(target)
        files = inventory(target)
        changes = {}
        for path in previous:
            with zipfile.ZipFile(path) as base:
                old = version(base)
                if tuple(map(int, old.split('.'))) >= tuple(map(int, new.split('.'))):
                    raise ValueError('Base must be older')
                before = inventory(base)
            # Two production builds can share a version number. The updater
            # selects only by version, so cover both installed inventories.
            changes.setdefault(old, set()).update(name for name, digest in files.items()
                                                  if before.get(name) != digest)
        for old, required in changes.items():
            delta = folder / f'delta-{old}-to-{new}.zip'
            changed = 0
            with zipfile.ZipFile(delta,'x',zipfile.ZIP_DEFLATED,compresslevel=6) as patch:
                index = []
                for name, digest in sorted(files.items()):
                    index.append(digest+'\t'+name+'\n')
                    if name in required:
                        patch.writestr(name,target.read(name))
                        changed += 1
                patch.writestr('files.sha256',''.join(index))
            print(delta,changed,'of',len(files),'files,',delta.stat().st_size,'bytes')


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('current',type=Path)
    cli.add_argument('previous',nargs='+',type=Path)
    args = cli.parse_args()
    build(args.previous,args.current,args.current.parent)
