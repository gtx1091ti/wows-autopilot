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
            plate_data=(p.parent in (ROOT/'assets/fleet/plate-views',ROOT/'assets/fleet/aim-policies')
                        and p.name in {k+'.bin' for k in (*'0123456789abcdef','panels')})
            if p.is_file() and '__pycache__' not in p.parts and (plate_data or
                    p.suffix in ('.py','.js','.cjs','.json','.xml','.swf')):
                put(p.relative_to(ROOT).as_posix(),p.read_bytes())
    for name in ('assets/battle-status.html','assets/sustained_lessons.json','requirements-runtime-vm.txt',
                 'requirements-vision-lock.txt','requirements-vision.txt','README.md','FLEET_MOTION.md','FIRE_TRACKING.md','THIRD_PARTY_NOTICES.md',
                 'Start.cmd','Setup.cmd','solver.py'):
        put(name,(ROOT/name).read_bytes())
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
