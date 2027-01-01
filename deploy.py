"""Stage a relocatable Windows distribution from a clean private checkout."""
from pathlib import Path
import argparse, hashlib, json, os, shutil, subprocess, sys, zipfile

ROOT=Path(__file__).resolve().parent
BUILD='13699633'

def sha(b):
    return hashlib.sha256(b).hexdigest()

def stage(destination):
    dest=Path(destination).resolve()
    if dest==ROOT or dest.exists() and any(dest.iterdir()):
        raise ValueError('select an empty installation directory')
    dest.mkdir(parents=True,exist_ok=True)
    files={}
    def put(name,data,digest=None):
        p=(dest/name).resolve()
        h=sha(data)
        if not p.is_relative_to(dest) or name in files or digest and h!=digest:
            raise ValueError('invalid or changed distribution file '+name)
        p.parent.mkdir(parents=True,exist_ok=True)
        with p.open('xb') as fp:fp.write(data)
        files[name]=h
    for folder in ('wows_autopilot','tools','schemas','assets/ballistics','assets/fleet','sandbox/AutoTask','sandbox/TelemetryProbe','sandbox/PortObserver'):
        for p in sorted((ROOT/folder).rglob('*')):
            if folder=='sandbox/PortObserver' and p.name!='Main.py':continue
            # The complete precomputed tables stay in the development tree as an oracle.
            if folder=='assets/fleet' and (p.name in ('plate-views.json','aim-policies.json') or
                    p.parent.name in ('plate-views','aim-policies')):
                continue
            if p.is_file() and '__pycache__' not in p.parts and p.suffix in ('.py','.js','.cjs','.json','.xml','.swf'):
                put(p.relative_to(ROOT).as_posix(),p.read_bytes())
    for name in ('assets/battle-status.html','assets/sustained_lessons.json','requirements-runtime-vm.txt',
                 'requirements-vision-lock.txt','requirements-vision.txt','README.md','FLEET_MOTION.md','FIRE_TRACKING.md','THIRD_PARTY_NOTICES.md',
                 'Start.cmd','Setup.cmd','solver.py'):
        put(name,(ROOT/name).read_bytes())
    from wows_autopilot.client_data.profile import MARKER,FORMAT
    kernels={n:sha for n,sha in files.items() if n in (
        'wows_autopilot/armor_geometry.py','wows_autopilot/section_evidence.py',
        'wows_autopilot/plate_views.py','wows_autopilot/aim_policies.py','wows_autopilot/fixed_aim.py',
        'tools/build_plate_views.py','tools/build_armor_exposure.py','tools/build_aim_policies.py')
        or n.startswith('wows_autopilot/client_data/')}
    put(MARKER,json.dumps(dict(format=FORMAT,build=BUILD,kernels=kernels),
                           sort_keys=True,separators=(',',':')).encode('utf8'))
    packs=ROOT/'runtime-data'
    for key,entries in json.loads((packs/'files.json').read_bytes()).items():
        if Path(key).name!=key:raise ValueError('invalid pack name')
        with zipfile.ZipFile(packs/key) as z:
            for name,digest in entries.items():
                put(name,z.read(name),digest)
    (dest/'vm-runtime-manifest.json').write_text(json.dumps(dict(build=BUILD,files=files),indent=2),encoding='utf8')
    print('Staged',len(files),'verified files at',dest)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('destination',type=Path)
    p.add_argument('--game',type=Path,help='also set up the staged installation for this client')
    args=p.parse_args()
    stage(args.destination)
    if args.game:
        subprocess.run([sys.executable,'solver.py','setup','--game',str(args.game.resolve())],
                       cwd=args.destination,check=True)
