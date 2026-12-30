"""Retire reproducible build copies after the publisher verifies a release.

This is deliberately not a global sweep. Only a freshly packaged version with
its own build record is eligible. No path in a receipt is a deletion target.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tarfile
import time
import zipfile

if __package__:
    from .make_delta import inventory, version
else:
    from make_delta import inventory, version

BUNDLE = 'WoWS-Autopilot-Win64.zip'
INSTALLERS = ('WoWS-Autopilot-Setup.exe', 'WoWS-Autopilot-Update.exe')
MARKER = 'release-work.json'
TRIAL = re.compile(r'(?:test-\d+(?:-final)?|check-\d+(?:-final)?|rebuilt|from\d+|from-cloud)')


def require(value, reason):
    if not value:
        raise ValueError(reason)


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def ordinary(path):
    st = path.lstat()
    return (not getattr(st, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            and (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode) and st.st_nlink == 1))


def managed(package):
    folder = package.parent
    return (package.name == BUNDLE and folder.parent.name == 'output'
            and re.fullmatch(r'release-\d+\.\d+\.\d+', folder.name))


def record_build(package):
    """Mark only controlled release builds. Standalone export paths are untouched."""
    package = Path(package).absolute()
    if not managed(package):
        return
    require(package.resolve() == package and ordinary(package), 'unexpected package location')
    with zipfile.ZipFile(package) as archive:
        ver = version(archive)
    require(package.parent.name == 'release-' + ver, 'release directory/version mismatch')
    with (package.parent / MARKER).open('x', encoding='utf8') as stream:
        json.dump(dict(version=ver, sha256=digest(package), built_ns=time.time_ns()), stream)


def fingerprint(path):
    s = path.lstat()
    return s.st_dev, s.st_ino, s.st_mtime_ns, s.st_size


def inspect_tree(root, limit):
    """Build a fixed file list. Unknown files or links make the whole tree ineligible."""
    require(root.is_relative_to(limit) and root != limit and root.resolve(strict=True) == root,
            'outside release work area')
    files, dirs = {}, []
    pending = [root]
    while pending:
        p = pending.pop()
        require(ordinary(p) and p.name != '.git', 'linked or special entry')
        if p.is_dir():
            dirs.append(p)
            pending.extend(p.iterdir())
        else:
            files[p.relative_to(root).as_posix()] = (p, fingerprint(p))
    return files, dirs


def same_files(files, expected):
    return (files.keys() == expected.keys() and
            all(digest(p) == expected[name] for name, (p, _) in files.items()))


def accepted_tests(group, commit):
    proof = read(group / 'committed-tests.json')
    return (proof.get('commit') == commit and proof.get('n', 0) > 0
            and proof.get('failed') == 0 and proof.get('errors') == 0)


def mock_install(group, app, build):
    """Recognize the empty client and the known two-install acceptance fixture only."""
    client = group / 'test-game'
    runtime = group / 'WoWSAutopilot'
    if not client.exists() or not runtime.exists():
        return []
    tx, td = inspect_tree(client, group)
    rx, rd = inspect_tree(runtime, group)
    stub = 'bin/' + str(build) + '/'
    prefix = stub + 'res_mods/'
    files = {
        'PnFModsLoader.py': b'',
        'PnFMods/TelemetryProbe/trace.jsonl': b'',
        'PnFMods/TelemetryProbe/snapshot.json': b'{}',
        'PnFMods/TelemetryProbe/pause.json': b'{"reason":"standalone_setup"}',
        'gui/uss_settings.xml': (
            b'<root><mods><xmlfile>keep-me</xmlfile><xmlfile>../unbound/mods/AutoTask/port.xml</xmlfile>'
            b'<swffile>../unbound/flash/AutoTaskPort.swf</swffile></mods></root>'),
    }
    expected = {prefix+k: hashlib.sha256(v).hexdigest() for k, v in files.items()}
    expected[stub+'bin64/WorldOfWarships64.exe'] = hashlib.sha256(b'').hexdigest()
    for key, value in app.items():
        if key.startswith('sandbox/AutoTask/gui/'):
            expected[prefix+key[len('sandbox/AutoTask/'):]] = value
        elif key.startswith('sandbox/') and key.endswith(('/Main.py','/fields.json')):
            expected[prefix+'PnFMods/'+key[8:]] = value
    if not same_files(tx, expected):
        return []
    extra = rx.keys() - app.keys()
    if extra:
        # Keep any real installer backup, extra logs or modified runtime.
        fixture = {s[len(prefix):] for s in expected if s.startswith(prefix)}
        fixture.remove('gui/uss_settings.xml')
        for key in extra:
            file = rx[key][0]
            if not re.fullmatch(r'install-backups/\d+/(created\.json|gui/uss_settings\.xml)', key):
                return []
            if file.name == 'created.json':
                if set(read(file)) != fixture:
                    return []
            elif file.read_bytes() != b'<root><mods><xmlfile>keep-me</xmlfile></mods></root>':
                return []
    if not same_files({k: v for k, v in rx.items() if k in app}, app):
        return []
    return [(client, tx, td), (runtime, rx, rd)]


def source_matches(repo, commit, folder, files):
    """Prove both the Git archive and its checkout, including Windows cmd line endings."""
    output = subprocess.check_output(['git', '-C', str(repo), 'ls-tree', '-rz', commit])
    blobs = {}
    for item in output.split(b'\0'):
        if item:
            prefix, name = item.split(b'\t', 1)
            mode, kind, object_id = prefix.split()
            if kind != b'blob' or mode not in (b'100644', b'100755'):
                return False
            blobs[name.decode('utf8')] = object_id.decode('ascii')
    if blobs.keys() != files.keys():
        return False
    seen = set()
    with tarfile.open(folder / 'source.tar', 'r:') as src:
        if src.pax_headers.get('comment') != commit:
            return False
        for member in src:
            if member.isdir():
                continue
            key = member.name
            if not member.isfile() or key not in files or key in seen:
                return False
            seen.add(key)
            p, info = files[key]
            if member.size != info[-1] or member.size > 256 * 1024**2:
                return False
            data = p.read_bytes()
            if src.extractfile(member).read() != data:
                return False
            if key.endswith('.cmd'):
                data = data.replace(b'\r\n', b'\n')
            if hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest() != blobs[key]:
                return False
    return seen == blobs.keys()


def plan_cleanup(folder, expected, official, commit, build):
    """Only known shapes; ignore all other outputs, verification records and baselines."""
    output = folder.parent
    plans, skipped = [], []

    def consider(p, matcher):
        try:
            files, dirs = inspect_tree(p, output)
            if files and matcher(files):
                plans.append((p, files, dirs))
            else:
                skipped.append([p.name, 'contents differ'])
        except (OSError, ValueError, tarfile.TarError, subprocess.CalledProcessError) as error:
            skipped.append([p.name, str(error)])

    app = {k.split('/', 1)[1]: v for k, v in expected.items() if k.startswith('WoWSAutopilot/')}
    for p in sorted(folder.iterdir()):
        if p.name == Path(BUNDLE).stem:
            consider(p, lambda files: same_files(files, expected))
        elif TRIAL.fullmatch(p.name):
            consider(p, lambda files: same_files(files, {k: v for k, v in expected.items() if k != 'Install.cmd'}))
        elif p.name == 'remote-proof':
            try:
                files, _ = inspect_tree(p, folder)
                for name, (file, meta) in files.items():
                    if file.suffix.lower() in ('.exe', '.zip') and digest(file) in official:
                        plans.append((file, {name: (file, meta)}, []))
            except (OSError, ValueError) as error:
                skipped.append([p.name, str(error)])
    if not commit:
        return plans, skipped
    repo = output.parent
    for prefix in ('acceptance-', 'package-check-'):
        group = output / (prefix + commit[:7])
        if not group.exists():
            continue
        try:
            require(ordinary(group) and group.resolve() == group and not (group / '.git').exists(),
                    'not an acceptance directory')
            check = read(group / 'check.json')
            require(check['commit'] == commit and check['installed_twice'] is True
                    and check['game_inputs'] == 0 and accepted_tests(group, commit),
                    'incomplete acceptance record')
            require(check['manifest'] == app['vm-runtime-manifest.json'], 'different acceptance build')
            subprocess.run(['git', '-C', str(repo), 'merge-base', '--is-ancestor', commit, 'HEAD'], check=True)
            runtime = group / 'WoWSAutopilot'
            if (group / 'test-game').exists():
                suite = mock_install(group, app, build)
                if not suite:
                    skipped.append([group.name, 'unrecognized test fixture'])
                plans.extend(suite)
            elif runtime.exists():
                consider(runtime, lambda files: same_files(files, app))
            archive = group / 'source.tar'
            if (group / 'src').is_dir() and archive.is_file() and ordinary(archive):
                stamp = fingerprint(archive)
                before = len(plans)
                consider(group / 'src', lambda files: source_matches(repo, commit, group, files))
                if len(plans) > before:
                    plans.append((archive, {'source.tar': (archive, stamp)}, []))
        except (OSError, ValueError, TypeError, KeyError, subprocess.CalledProcessError) as error:
            skipped.append([group.name, str(error)])
    return plans, skipped


def finish(package, verified_sha256, *, dual=False):
    """Called only after the channel's signed readback has succeeded."""
    package = Path(package).absolute()
    require(managed(package) and package.resolve(strict=True) == package, 'unexpected release location')
    folder = package.parent
    marker = read(folder / MARKER)
    ver = marker['version']
    require(folder.name == 'release-' + ver and marker['sha256'] == verified_sha256 == digest(package),
            'wrong release payload')
    with zipfile.ZipFile(package) as archive:
        require(version(archive) == ver, 'wrong package version')
        expected = inventory(archive)
        expected['Install.cmd'] = hashlib.sha256(archive.read('Install.cmd')).hexdigest()
    official = {verified_sha256}
    commit = None
    build = None
    routing = None
    plan_path = folder / 'onedrive-plan.json'
    if plan_path.is_file():
        plan = read(plan_path)
        proof = read(folder / 'channel-readback.json')
        require(proof['verified'] is True and proof['version'] == plan['version'] == ver
                and proof['plan'] == digest(plan_path) and proof['catalog'] == digest(folder / 'latest.json')
                and plan['assets'][BUNDLE]['sha256'] == verified_sha256,
                'unverified OneDrive grouping')
        routing = {}
        for base, name in plan['routes'].items():
            require(re.fullmatch(r'(?:shared-[0-9a-f]{64}|delta-\d+\.\d+\.\d+-to-' +
                                 re.escape(ver) + r')\.zip', name), 'unexpected shared delta name')
            artifact = plan['assets'][name]
            if artifact['sha256'] not in official:
                path = folder / name
                require(path.resolve(strict=True) == path and digest(path) == artifact['sha256'],
                        'shared payload changed')
                official.add(artifact['sha256'])
            routing[base] = artifact['sha256']
        require(len(set(routing.values())) <= 4 and len(routing) == proof['routes'],
                'unexpected shared upgrade count')
    if dual or (folder / 'build-info.json').exists() or (folder / 'github-published.json').exists():
        info = read(folder / 'build-info.json')
        github = read(folder / 'github-published.json')
        checked = read(folder / 'offline-verification.json')
        commit = info['commit']
        build = info['build']
        consumer = read(folder / 'consumer-verified.json')
        if routing is None:
            routing = {v: info['files'][f'delta-{v}-to-{ver}.zip']['sha256'] for v in checked}
        require(consumer['version'] == ver and consumer['commit'] == commit
                and consumer['sha256'] == verified_sha256 and set(routing) == set(checked)
                and consumer['from'] in checked and consumer['delta'] == routing[consumer['from']],
                'no verified consumer download')
        require(re.fullmatch(r'[0-9a-f]{40}', commit) and info['version'] == ver
                and github['commit'] == commit and github['tag'] == 'v' + ver
                and github['checked_updater'] is True
                and set(github['verified']) == {BUNDLE, *INSTALLERS}, 'missing GitHub acceptance')
        require(info['files'][BUNDLE]['sha256'] == verified_sha256 and checked,
                'missing release verification')
        for name, item in info['files'].items():
            require(Path(name).name == name and (name in (BUNDLE, *INSTALLERS)
                    or re.fullmatch(r'delta-\d+\.\d+\.\d+-to-' + re.escape(ver) + r'\.zip', name)),
                    'unexpected release file')
            p = folder / name
            require(p.stat().st_size == item['bytes'] and digest(p) == item['sha256'], 'artifact differs')
            official.add(item['sha256'])
        for name in INSTALLERS:
            require(name in info['files'], 'missing installer')
        require(set(info['files']) == {BUNDLE, *INSTALLERS, *(f'delta-{v}-to-{ver}.zip' for v in checked)}
                and all(row['files'] == len(expected)-1 for row in checked.values()),
                'incomplete upgrade checks')
    if commit:
        for name in ('acceptance-', 'package-check-'):
            group = folder.parent / (name + commit[:7])
            if group.is_dir() and ordinary(group) and (group / 'check.json').is_file():
                if read(group / 'check.json').get('commit') == commit:
                    require(accepted_tests(group, commit), 'acceptance tests did not pass')
    plans, skipped = plan_cleanup(folder, expected, official, commit, build)
    receipt = folder / ('cleanup-' + str(time.time_ns()) + '.jsonl')
    count = total = 0
    with receipt.open('x', encoding='utf8') as log:
        def record(**data):
            print(json.dumps(data, ensure_ascii=False), file=log, flush=True)
        record(version=ver, commit=commit, sha256=verified_sha256, skipped=skipped)
        for p, files, dirs in plans:
            try:
                require(p.resolve(strict=True) == p and p.is_relative_to(folder.parent), 'changed root')
                require(all(ordinary(q) and q.resolve() == q for q in dirs), 'changed directory')
                require(all(ordinary(q) and fingerprint(q) == stamp for q, stamp in files.values()),
                        'changed files')
                for file, stamp in files.values():
                    file.unlink()
                    total += stamp[-1]
                    count += 1
                for directory in reversed(dirs):
                    directory.rmdir()
                record(removed=p.relative_to(folder.parent).as_posix(), files=len(files))
            except (OSError, ValueError) as error:
                record(retained=str(p), error=str(error))
        record(removed_files=count, logical_bytes=total)
    print('Release cleanup:', count, 'files;', total, 'bytes;', receipt.name)
    return count


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('package', type=Path)
    cli.add_argument('verified_sha256')
    cli.add_argument('--dual', action='store_true')
    args = cli.parse_args()
    finish(args.package, args.verified_sha256, dual=args.dual)
