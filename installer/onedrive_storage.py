"""Compact, backward-compatible OneDrive payloads for the signed Windows updater."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile

if __package__:
    from .make_delta import inventory, version
else:
    from make_delta import inventory, version


BUNDLE = 'WoWS-Autopilot-Win64.zip'
INSTALLERS = ('WoWS-Autopilot-Setup.exe', 'WoWS-Autopilot-Update.exe')
PLAN = 'onedrive-plan.json'
NUMBER = r'\d+\.\d+\.\d+'
HEX = r'[0-9a-f]{64}'
ALLOWED = re.compile(rf'packages/{HEX}(?:-[0-9a-f]{{7,40}})?\.zip|'
                     rf'updaters/{NUMBER}/WoWS-Autopilot-(?:Update|Setup)\.exe')


def require(condition, why):
    if not condition:
        raise ValueError(why)


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def save(path, data):
    if path.exists():
        require(path.resolve() == path.absolute(), 'Unexpected output link')
    path.write_bytes(json.dumps(data, indent=2, ensure_ascii=False).encode())


def order(s):
    require(isinstance(s, str) and re.fullmatch(NUMBER, s), 'Invalid base version')
    return tuple(map(int, s.split('.')))


def groups(changes, costs, index_size):
    """Keep the newest two downloads small. Split older versions at the
    minimum aggregate transfer cost of two contiguous shared upgrades.
    Cost is compressed target data plus file names and the common inventory.
    """
    ordered = sorted(changes, key=order)
    if len(ordered) <= 4:
        return [[v] for v in ordered]
    older = ordered[:-2]

    def cumulative(sequence):
        result, seen, total = [], set(), index_size
        for v in sequence:
            total += sum(costs[key] for key in changes[v] - seen)
            seen.update(changes[v])
            result.append(total)
        return result

    left = cumulative(older)
    right = cumulative(reversed(older))
    n = len(older)
    cut = min(range(1, n), key=lambda i: (i * left[i-1] + (n-i) * right[n-i-1],
                                         left[i-1] + right[n-i-1], i))
    return [older[:cut], older[cut:], [ordered[-2]], [ordered[-1]]]


def checked_members(path, index, target):
    with zipfile.ZipFile(path) as patch:
        names = patch.namelist()
        require(len(set(names)) == len(names) and patch.read('files.sha256') == index,
                'Delta inventory differs from the full package')
        selected = set(names) - {'files.sha256'}
        require(selected <= target.keys(), 'Delta has unexpected members')
        sizes = {}
        for k in selected:
            with patch.open(k) as stream:
                require(hashlib.file_digest(stream, 'sha256').hexdigest() == target[k],
                        'Unexpected delta member: ' + k)
            sizes[k] = patch.getinfo(k).compress_size + 76 + 2 * len(k.encode())
        return frozenset(selected), sizes


def compact(package):
    """Use verified direct deltas as evidence. Never discard local baselines."""
    folder = package.parent
    require(package.name == BUNDLE and package.resolve() == package.absolute(), 'Unexpected package')
    info_file = folder / 'build-info.json'
    info = read(info_file) if info_file.exists() else None
    suffix = ''
    if info:
        commit = info['commit']
        require(re.fullmatch('[0-9a-f]{40}', commit), 'Unexpected commit')
        suffix = '-' + commit[:7]

    def local(name):
        item = folder / name
        require(item.is_file() and item.resolve() == item.absolute() and item.parent == folder,
                'Missing or unsafe package file: ' + name)
        row = dict(file=name, bytes=item.stat().st_size, sha256=digest(item))
        if info and not name.startswith('shared-'):
            expected = info['files'][name]
            require(all(expected[k] == row[k] for k in ('bytes', 'sha256')), 'Release digest mismatch')
        return row

    assets = {}
    with zipfile.ZipFile(package) as target:
        ver = version(target)
        require(not info or info['version'] == ver, 'Build version changed')
        for name in (*INSTALLERS, BUNDLE):
            row = local(name)
            row['object'] = ('updaters/' + ver + '/' + name if name in INSTALLERS else
                             'packages/' + row['sha256'] + suffix + '.zip')
            assets[name] = row
        table = inventory(target)
        index = ''.join(h + '\t' + k + '\n' for k, h in sorted(table.items())).encode()
        paths, costs, changes, sources = {}, {}, {}, {}
        files = sorted(p.name for p in folder.glob('delta-*-to-' + ver + '.zip'))
        if info:
            require(set(files) == {p for p in info['files'] if p.startswith('delta-')},
                    'Missing or extra direct deltas')
        for name in files:
            m = re.fullmatch(rf'delta-({NUMBER})-to-{re.escape(ver)}\.zip', name)
            require(m and order(m[1]) < order(ver), 'Invalid delta version')
            row = local(name)
            keys, sizes = checked_members(folder / name, index, table)
            costs.update(sizes)
            changes[m[1]] = keys
            paths.setdefault(keys, row)
            sources[m[1]] = row['sha256']

        routes = {}
        for group in groups(changes, costs, len(index)):
            required = frozenset().union(*(changes[v] for v in group))
            # An early version is not necessarily a superset: changes may
            # have been reverted. Materialize the actual union if necessary.
            if required not in paths:
                key = hashlib.sha256(index + b'\0' + '\n'.join(sorted(required)).encode()).hexdigest()
                name = 'shared-' + key + '.zip'
                path = folder / name
                if not path.exists():
                    with zipfile.ZipFile(path, 'x', zipfile.ZIP_DEFLATED, compresslevel=6) as patch:
                        for member in sorted(required):
                            patch.writestr(member, target.read(member))
                        patch.writestr('files.sha256', index)
                require(checked_members(path, index, table)[0] == required, 'Shared archive mismatch')
                paths[required] = local(name)
            row = dict(paths[required])
            require(row['bytes'] < assets[BUNDLE]['bytes'], 'Shared delta would require a full download')
            row['object'] = 'packages/' + row['sha256'] + suffix + '.zip'
            assets[row['file']] = row
            for base in group:
                require(changes[base] <= required, 'Shared upgrade is incomplete')
                routes[base] = row['file']

    require(set(routes) == set(changes) and len(assets) <= 7, 'Invalid coverage')
    require(len({a['sha256'] for a in assets.values()}) == len(assets), 'Duplicate payloads')
    result = dict(schema=1, version=ver, routes=routes, assets=assets, direct=sources)
    save(folder / PLAN, result)
    return result


def listing(run):
    items = json.loads(run('lsjson', '', '--recursive', '--hash'))
    files, dirs = {}, set()
    for row in items:
        k = row['Path']
        require(k not in files and k not in dirs, 'Duplicate OneDrive path')
        if row['IsDir']:
            dirs.add(k)
        else:
            files[k] = {field: row.get(field) for field in ('Size', 'Hashes', 'ModTime')}
    return dict(files=files, dirs=sorted(dirs))


def drop_candidates(before, now, keep):
    """Only app-generated objects from the verified pre-publication snapshot."""
    current = now['files']
    require(set(keep) <= current.keys(), 'Incomplete new release')
    require(all(current[k]['Size'] == n and current[k]['Hashes'] for k, n in keep.items()),
            'OneDrive object size or hash missing')
    old = set(current) - set(keep)
    for key in old:
        if (not ALLOWED.fullmatch(key) or not current[key].get('Hashes')
                or before['files'].get(key) != current[key]):
            raise ValueError('Unknown or modified remote object, preserving: ' + key)
    return sorted(old)


def remote_control(folder, tool, config, remote, action):
    require(re.fullmatch(r'[\w-]+:WoWS-Mod-Releases/Autopilot', remote), 'Unexpected release scope')
    def run(command, suffix, *args):
        path = remote + ('/' + suffix if suffix else '')
        return subprocess.check_output([tool, '--config', config, command, path, *args], timeout=600)

    previous = folder / 'onedrive-before.json'
    if action == 'snapshot':
        rows = listing(run)
        require(all(k == 'latest.json' or ALLOWED.fullmatch(k) for k in rows['files']),
                'Unknown object in the dedicated OneDrive channel')
        require(all(k in ('packages', 'updaters') or re.fullmatch('updaters/' + NUMBER, k)
                    for k in rows['dirs']), 'Unexpected directory in the dedicated channel')
        # Do not absorb unrelated files appearing after the first upload.
        if previous.exists():
            first = read(previous)
            for k, row in first['files'].items():
                if k != 'latest.json' and k in rows['files']:
                    require(rows['files'][k] == row, 'Previous upload changed')
        else:
            save(previous, rows)
        return

    plan = read(folder / PLAN)
    latest = folder / 'latest.json'
    proof = read(folder / 'channel-readback.json')
    require(proof['plan'] == digest(folder / PLAN) and proof['catalog'] == digest(latest)
            and proof['version'] == plan['version'] and proof['verified'] is True,
            'Missing confirmed client readback')
    require(json.loads(run('cat', 'latest.json')) == read(latest), 'Current signed release changed')
    expected = {q['object']: q['bytes'] for q in plan['assets'].values()}
    require(len(expected) == len(plan['assets']) <= 7 and all(ALLOWED.fullmatch(k) for k in expected),
            'Unexpected cloud artifact set')
    expected['latest.json'] = latest.stat().st_size
    before, now = read(previous), listing(run)
    old = drop_candidates(before, now, expected)
    allowed_dirs = set(before['dirs']) | {'packages', 'updaters', 'updaters/' + plan['version']}
    require(set(now['dirs']) <= allowed_dirs, 'New unknown OneDrive directory')
    # Match local payloads to the actual remote hashes including the setup EXE.
    with tempfile.TemporaryDirectory(dir=folder, prefix='check-channel-') as tmp:
        import os
        import shutil
        for name, q in plan['assets'].items():
            src = folder / name
            require(src.name == name and src.resolve() == src.absolute() and digest(src) == q['sha256'],
                    'Unsafe or changed local payload')
            dest = Path(tmp) / q['object']
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(src, dest)
            except OSError:
                shutil.copyfile(src, dest)
        shutil.copyfile(latest, Path(tmp) / 'latest.json')
        subprocess.run([tool, '--config', config, 'check', tmp, remote, '--one-way'], check=True, timeout=600)
    require(len({(now['files'][k]['Size'], json.dumps(now['files'][k]['Hashes'], sort_keys=True))
                 for k in expected}) == len(expected), 'Duplicate current content')

    preview = folder / 'onedrive-preview.json'
    manifest = folder / 'onedrive-obsolete.txt'
    content = ''.join(k + '\n' for k in old).encode('ascii')
    args = ['--files-from-raw', str(manifest), '--onedrive-hard-delete=false',
            '--max-delete', str(len(old)), '--retries', '1']
    if action == 'preview':
        require(manifest.resolve() == manifest.absolute(), 'Unexpected manifest link')
        manifest.write_bytes(content)
        if old:
            run('delete', '', *args, '--dry-run')
        save(preview, dict(keep=expected, before=now, obsolete=old))
        print('Obsolete objects:', len(old), 'retained:', len(expected))
        return
    require(action == 'prune', 'Unexpected cleanup mode')
    approved = read(preview)
    require(approved == dict(keep=expected, before=now, obsolete=old)
            and manifest.read_bytes() == content, 'Inventory changed after preview')
    if old:
        run('delete', '', *args)
    remaining = listing(run)
    require(set(remaining['files']) == set(expected), 'Unexpected remaining files')
    for directory in remaining['dirs']:
        if (re.fullmatch('updaters/' + NUMBER, directory) and directory in before['dirs']
                and not any(k.startswith(directory + '/') for k in expected)):
            run('rmdir', directory, '--onedrive-hard-delete=false')
    final = listing(run)
    require(final['files'] == {k: now['files'][k] for k in expected}
            and set(final['dirs']) == {'packages', 'updaters', 'updaters/' + plan['version']},
            'Unexpected final release contents')
    require(json.loads(run('cat', 'latest.json')) == read(latest), 'Signed release changed during cleanup')
    result = dict(version=plan['version'], files=len(expected), bytes=sum(expected.values()),
                  patches=len(set(plan['routes'].values())), upgrades=len(plan['routes']),
                  recycled=len(old), recycled_bytes=sum(now['files'][k]['Size'] for k in old),
                  duplicates=0, extra=0)
    save(folder / 'onedrive-verified.json', result)
    print(json.dumps(result))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('action', choices=['plan', 'snapshot', 'preview', 'prune'])
    cli.add_argument('package', type=Path)
    cli.add_argument('--rclone')
    cli.add_argument('--config')
    cli.add_argument('--remote')
    opts = cli.parse_args()
    if opts.action == 'plan':
        plan = compact(opts.package.absolute())
        print('Validated', len(plan['routes']), 'paths using', len(plan['assets'])-3, 'shared deltas')
    else:
        remote_control(opts.package.absolute().parent, opts.rclone, opts.config, opts.remote, opts.action)
