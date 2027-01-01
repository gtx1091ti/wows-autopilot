"""Build a relocatable solver package or verify it without game input."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.runtime_paths import BUILD,game_executable,probe_directory,reviewed_evidence

OUTPUTS=('board-planner-input','camera-response-calibration','controlled-motion-candidate-v8',
         'controlled-motion-candidate-v9','live-expanded-ship-catalog','live-motion-profile','map-catalog',
         'map-scale-validation','probe-capture-limit-validation','schlieffen-secondary-mounts',
         'scope-camera-response-reference','shiptool-schlieffen-reference','tactical-ship-catalog',
         'wide-camera-response-calibration','wp-reports/C1-field-cache-bindings','wp-reports/WP14-measured-margins')
MANIFEST='vm-runtime-manifest.json'


def read(path):
    return json.loads(path.read_bytes())


def files():
    paths={ROOT/n for n in ('VM_MIGRATION.md','FLEET_MOTION.md','THIRD_PARTY_NOTICES.md','requirements-runtime-vm.txt',
                              'requirements-vision.txt','requirements-vision-lock.txt')}
    paths.add(ROOT/'sandbox/PortObserver/Main.py')
    for name in ('wows_autopilot','tools','assets','schemas','tests','sandbox/TelemetryProbe','sandbox/AutoTask'):
        paths.update(p for p in (ROOT/name).rglob('*') if p.is_file() and '__pycache__' not in p.parts
                     and not p.suffix.lower() in ('.pyc','.pyo','.nbc','.nbi'))
    paths.update(ROOT/n for n in ('Start.cmd','Setup.cmd','solver.py'))
    paths.update(ROOT/'output'/(n+'.json') for n in OUTPUTS)
    for review in ('main-lock-live-validation','main-lock-multi-live-validation','ranging-semantics-live-validation'):
        data=read(ROOT/'assets/ui'/BUILD/(review+'.json'))
        paths.add(reviewed_evidence(ROOT,data['source_jsonl']))
    for field in read(ROOT/'output/wp-reports/C1-field-cache-bindings.json'):
        paths.add(ROOT/field['field'])
    return sorted(paths)


def package(destination):
    destination=destination.resolve()
    source=files()
    manifest={}
    for p in source:
        with p.open('rb') as fp:manifest[p.resolve().relative_to(ROOT).as_posix()]=hashlib.file_digest(fp,'sha256').hexdigest()
    destination.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(destination,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=3) as z:
        for name in manifest:z.write(ROOT/name,name)
        z.writestr(MANIFEST,json.dumps(dict(build=BUILD,files=manifest),indent=2))
    print(f'{destination} ({len(manifest)} files, {destination.stat().st_size:,} bytes)')


def verify(client):
    from tools.run_director_training import source_hashes
    from wows_autopilot.main_factory import load_main_pipeline
    from wows_autopilot.motion_runtime import load_shared_motion
    from wows_autopilot.static_map_dimensions import load_default_static_maps
    manifest=read(ROOT/MANIFEST)
    if manifest.get('build')!=BUILD:raise ValueError('manifest build mismatch')
    for name,expected in manifest['files'].items():
        path=(ROOT/name).resolve()
        if not path.is_relative_to(ROOT):raise ValueError('invalid manifest path')
        with path.open('rb') as fp:
            if hashlib.file_digest(fp,'sha256').hexdigest()!=expected:raise ValueError(f'file hash mismatch: {name}')
    from wows_autopilot.client_data.profile import active,verify_files
    if active():verify_files(ROOT)
    hashes=source_hashes()
    if any(manifest['files'].get(n)!=digest for n,digest in hashes.items()):raise ValueError('unpackaged runtime dependency')
    probe_hash=manifest['files']['sandbox/TelemetryProbe/Main.py']
    evidence=read(ROOT/'output/probe-capture-limit-validation.json')
    if not evidence.get('passed') or evidence['source_sha256']!=probe_hash:raise ValueError('probe validation mismatch')
    fields=read(ROOT/'output/wp-reports/C1-field-cache-bindings.json')
    for f in fields:
        if manifest['files'].get(f['field'])!=f['sha256']:raise ValueError(f"unverified terrain field: {f['map']}")
    model,bundle=load_shared_motion(ROOT,candidate_path='output/controlled-motion-candidate-v9.json')
    load_main_pipeline(ROOT,max_shots=1,max_engagement_range_km=16,require_fast_weapon=True)
    load_default_static_maps()
    from wows_autopilot.alpha_capsule import AlphaCapsule  # exercise Numba import
    # The adapter constructor loads both resources. Also verify that the
    # first real prepare() call accepts each supported identity before use.
    subprocess.run(['node','tools/check_decision_foundation.cjs','--director-smoke','--shared-bundle-stdin'],
                   input=json.dumps(bundle,allow_nan=False).encode('utf8'),
                   cwd=ROOT,check=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if client:
        probe=probe_directory()
        if not game_executable().is_file() or not (probe.parents[1]/'PnFModsLoader.py').is_file():raise ValueError('game executable or loader missing')
        status=read(probe/'paused-status.json')
        if (not (probe/'pause.json').exists() or status.get('state')!='paused' or status.get('event_rearm_protocol')!=1
                or status.get('loaded_source_sha256')!=probe_hash or hashlib.sha256((probe/'Main.py').read_bytes()).hexdigest()!=probe_hash):
            raise ValueError('guest probe has not acknowledged paused load with current fingerprint')
        from wows_autopilot.windows_input import WindowBinding,Win32Backend
        binding=WindowBinding(**read(ROOT/'evidence/live-window.json'))
        if Path(binding.executable)!=game_executable():raise ValueError('guest executable binding mismatch')
        Win32Backend(binding).assert_target()
    print(json.dumps(dict(files=len(manifest['files']),runtime_sources=len(hashes),terrain_fields=len(fields),
                          motion=bundle['identity']['candidate_path'],client_checked=client,inputs_sent=0)))


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    sub=ap.add_subparsers(dest='action',required=True)
    sub.add_parser('pack').add_argument('destination',type=Path)
    sub.add_parser('verify').add_argument('--client',action='store_true')
    a=ap.parse_args()
    package(a.destination) if a.action=='pack' else verify(a.client)
