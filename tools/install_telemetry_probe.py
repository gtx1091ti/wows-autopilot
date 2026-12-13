"""Install only our own standalone probe into the explicitly verified build."""
import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--game', type=Path, required=True)
    parser.add_argument('--build', required=True)
    parser.add_argument('--upgrade', action='store_true')
    parser.add_argument('--start-paused', action='store_true', help='fresh guest install: arm lifecycle events, wait for an explicit battle stage')
    args = parser.parse_args()
    if args.start_paused and args.upgrade:parser.error('--start-paused is for a new installation')
    if not args.build.isdigit():
        raise ValueError('build must be numeric')
    game = args.game.resolve()
    build = game / 'bin' / args.build
    if not (build / 'bin64/WorldOfWarships64.exe').is_file():
        raise ValueError('selected build executable missing')
    base = build / 'res_mods'
    if not (base / 'PnFModsLoader.py').is_file():
        raise RuntimeError('existing shared ModsAPI loader missing; inspect before installing')
    target = base / 'PnFMods/TelemetryProbe'
    if target.exists() and not args.upgrade:
        raise RuntimeError('probe directory exists; refusing to overwrite')
    source = (ROOT / 'sandbox/TelemetryProbe/Main.py').read_bytes()
    compile(source, 'Main.py', 'exec')
    if args.upgrade:
        old = json.loads((ROOT/'output/telemetry-installation.json').read_text())
        if Path(old['probe_directory']).resolve() != target.resolve():
            raise RuntimeError('installation identity mismatch')
        if hashlib.sha256((target/'Main.py').read_bytes()).hexdigest() != old['source_sha256']:
            raise RuntimeError('installed source modified outside this installer')
        (ROOT/'evidence/telemetry').mkdir(parents=True,exist_ok=True)
        (ROOT/'evidence/telemetry'/('source-'+old['source_sha256']+'.py')).write_bytes((target/'Main.py').read_bytes())
    else:
        target.mkdir(parents=True)
    if args.start_paused:
        fields=json.loads((ROOT/'sandbox/TelemetryProbe/fields.json').read_bytes())
        fields['enable_event_rearm']=True
        (target/'fields.json').write_text(json.dumps(fields),encoding='utf8')
        (target/'pause.json').write_text(json.dumps({'reason':'initial_guest_install'}),encoding='utf8')
    (target / 'Main.py').write_bytes(source)
    if not args.upgrade:
        (target / 'snapshot.json').write_text('{}', encoding='utf-8')
        (target / 'trace.jsonl').write_text('', encoding='utf-8')
    manifest = {'target_build': args.build, 'probe_directory': str(target),
                'source_sha256': hashlib.sha256(source).hexdigest(),
                'read_only': False, 'read_only_gameplay': True, 'optional_owned_ui_projection': True, 'runtime_verified': False,
                'shared_loader_modified': False, 'existing_mods_modified': False}
    (ROOT / 'output/telemetry-installation.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    print(json.dumps(manifest, indent=2))


if __name__ == '__main__':
    main()
