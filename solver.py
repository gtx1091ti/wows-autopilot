"""Self-contained Windows launcher. No scheduled task or external launcher scripts."""
from pathlib import Path
import argparse, json, os, shutil, subprocess, sys, time
from xml.etree import ElementTree as ET

ROOT=Path(__file__).resolve().parent
BUILD='13699633'
RUNTIME=ROOT/'.venv-runtime/Scripts/python.exe'
VISION=ROOT/'.venv/Scripts/python.exe'
CONFIG=ROOT/'installation.json'
MANIFEST=ROOT/'vm-runtime-manifest.json'
DEFAULT_USS=b'<uss_settings.xml><default><xmlfile>../unbound/styles.xml</xmlfile><xmlfile>../unbound/markup.xml</xmlfile><swffile>USSExpressions.swf</swffile></default><mods></mods></uss_settings.xml>'

def write(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(path.name+'.setup-part')
    with tmp.open('xb') as f:f.write(data)
    tmp.replace(path)

def configure_mods(game):
    build=game/'bin'/BUILD
    if not (build/'bin64/WorldOfWarships64.exe').is_file():raise ValueError('unsupported client build or game root')
    install_mod_files(build/'res_mods')


def install_mod_files(base, *, backup_existing=True):
    settings=base/'gui/uss_settings.xml'
    src=ROOT/'sandbox'
    files={'PnFMods/TelemetryProbe/Main.py':(src/'TelemetryProbe/Main.py').read_bytes(),
           'PnFMods/AutoTask/Main.py':(src/'AutoTask/Main.py').read_bytes()}
    observer=src/'PortObserver/Main.py'
    if observer.is_file():
        files['PnFMods/PortObserver/Main.py']=observer.read_bytes()
    for p in (src/'AutoTask/gui').rglob('*'):
        if p.is_file():files[p.relative_to(src/'AutoTask').as_posix()]=p.read_bytes()
    files['gui/uss_settings.xml']=merged_settings(settings)
    install_probe_files(base,files,src,backup_existing)


def merged_settings(settings):
    old=settings.read_bytes() if settings.exists() else DEFAULT_USS
    text=old.decode('utf-8-sig')
    doc=ET.fromstring(text)
    mods=doc.find('mods')
    if mods is None:raise ValueError('unexpected uss_settings.xml layout')
    if not len(mods) and '</mods>' not in text:
        import re
        text=re.sub(r'<mods\s*/>', '<mods></mods>',text,count=1)
    if text.count('</mods>')!=1:raise ValueError('unexpected uss_settings.xml layout')
    for tag,value in [('xmlfile','../unbound/mods/AutoTask/port.xml'),('swffile','../unbound/flash/AutoTaskPort.swf')]:
        if value not in [v.text for v in mods.findall(tag)]:
            text=text.replace('</mods>',f'<{tag}>{value}</{tag}></mods>')
    ET.fromstring(text)
    return text.encode('utf8')


def install_probe_files(base,files,src,backup_existing):
    if not (base/'PnFModsLoader.py').exists():files['PnFModsLoader.py']=b''
    probe=base/'PnFMods/TelemetryProbe'
    fields=json.loads((src/'TelemetryProbe/fields.json').read_bytes())
    fields['enable_event_rearm']=True
    files['PnFMods/TelemetryProbe/fields.json']=json.dumps(fields).encode()
    files['PnFMods/TelemetryProbe/pause.json']=b'{"reason":"standalone_setup"}'
    for name,b in [('snapshot.json',b'{}'),('trace.jsonl',b'')]:
        if not (probe/name).exists():files['PnFMods/TelemetryProbe/'+name]=b
    before={}
    for key,data in files.items():
        path=base/key
        if not path.resolve().is_relative_to(base.resolve()):raise ValueError('mod path escapes game')
        if not path.exists():before[key]=None
        elif path.read_bytes()!=data:before[key]=path.read_bytes()
    if not before:return
    if backup_existing:
        backup=ROOT/'install-backups'/str(time.time_ns())
        for key,data in before.items():
            if data is not None:write(backup/key,data)
        write(backup/'created.json',json.dumps([k for k,v in before.items() if v is None]).encode())
    elif any(data is not None for data in before.values()):
        raise ValueError('portable staging requires a fresh directory')
    done=[]
    try:
        for key in before:
            write(base/key,files[key])
            done.append(key)
    except BaseException:
        for key in reversed(done):
            if before[key] is None:(base/key).unlink()
            else:write(base/key,before[key])
        raise

def run(command,**kwargs):
    return subprocess.run(command,cwd=ROOT,check=True,**kwargs)

def setup(game):
    if os.name!='nt' or sys.version_info[:2]!=(3,13):raise RuntimeError('Windows and Python 3.13 required')
    if not MANIFEST.exists():raise RuntimeError('first stage a deployment with deploy.py')
    if b'worldofwarships64.exe' in subprocess.check_output(['tasklist','/fo','csv']).lower():
        raise RuntimeError('exit the client before setup')
    game=game.resolve()
    if not (game/'bin'/BUILD/'bin64/WorldOfWarships64.exe').is_file():raise ValueError('unsupported game build')
    os.environ['WOWS_GAME_ROOT']=str(game)
    for py,req in [(RUNTIME,'requirements-runtime-vm.txt'),(VISION,'requirements-vision-lock.txt')]:
        if not py.exists():run([sys.executable,'-m','venv',py.parents[1]])
        run([py,'-m','pip','install','-r',req])
        run([py,'-m','pip','check'])
    node=shutil.which('node')
    if not node:raise RuntimeError('Node.js required on PATH')
    run([node,'--version'])
    run([RUNTIME,'tools/vm_runtime.py','verify'])
    run([VISION,'-c','from rapidocr_onnxruntime import RapidOCR;RapidOCR(use_angle_cls=False)'])
    initialize_state()
    run([RUNTIME,'-c','from solver import warm_cache; warm_cache()'])
    configure_mods(game)
    write(CONFIG,json.dumps({'game':str(game),'build':BUILD},ensure_ascii=False).encode('utf8'))

def warm_cache():
    from types import SimpleNamespace as NS
    import numpy as np
    from wows_autopilot.alpha_capsule import AlphaCapsule
    # Numba specializes writable and read-only NumPy views separately.
    # Packed terrain masks are read-only. Compile both before the first match.
    for writable in (True,False):
        mask=np.zeros((8,8),bool)
        mask.flags.writeable=writable
        AlphaCapsule(NS(width=42.,height=42.),NS(edges=np.empty((0,2,2))),mask,
                     dict(x=0.,y=0.,width=1.,height=1.))

def initialize_state():
    for path in ('evidence/telemetry/trials','output/auto-task','output/map-distance-fields/packed'):
        (ROOT/path).mkdir(parents=True,exist_ok=True)
    # Fixed state slots are overwritten, not created per match.
    for key in ('evidence/live-window.json','output/service.lock','output/live-battle-status.json','output/auto-task-status.json',
                'output/asymmetric-battle-fields.json','output/asymmetric-battle-staged-plan.json',
                'output/asymmetric-battle-live-plan.json'):
        if not (ROOT/key).exists():write(ROOT/key,b'{}')

def main():
    os.chdir(ROOT)
    os.environ.update(PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1',WOWS_REPLAY_ONLY='1')
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',nargs='?',default='start',choices=['setup','verify','start','board','daemon','client','once'])
    parser.add_argument('--game',type=Path)
    parser.add_argument('--listen',default='127.0.0.1')
    parser.add_argument('--port',type=int,default=8766)
    args=parser.parse_args()
    if args.mode=='setup':
        if not args.game:parser.error('--game required')
        return setup(args.game)
    if (ROOT/'node.exe').is_file():
        os.environ['PATH']=str(ROOT)+os.pathsep+os.environ.get('PATH','')
        game=ROOT.parent
        if args.mode!='verify' and not (game/'bin'/BUILD/'bin64/WorldOfWarships64.exe').is_file():
            raise ValueError('Run Install.cmd to install beside the supported game client')
        os.environ['WOWS_GAME_ROOT']=str(game)
        if args.mode!='verify':
            initialize_state()
    elif CONFIG.is_file():
        os.environ['WOWS_GAME_ROOT']=json.loads(CONFIG.read_bytes())['game']
    if args.mode=='verify':
        return run([sys.executable,'tools/vm_runtime.py','verify'])
    board=[RUNTIME,'tools/serve_battle_status.py','--listen',args.listen,'--port',str(args.port)]
    if args.mode=='board':return run(board)
    if 'WOWS_GAME_ROOT' not in os.environ:raise ValueError('installation missing')
    if args.mode=='client':return run([VISION,'tools/launch_vm_client.py','--ensure-port'])
    import msvcrt
    with (ROOT/'output/service.lock').open('a+b') as lock:
        try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:raise RuntimeError('another solver service is running')
        if args.mode=='once':
            print('Focus the game window within 5 seconds.',flush=True)
            time.sleep(5)
            run([RUNTIME,'tools/bind_foreground_game.py'])
            run([RUNTIME,'tools/vm_runtime.py','verify','--client'])
            return run([RUNTIME,'tools/run_asymmetric_battle.py','--execute','--next-battle','--auto-queue','--queue-wait-seconds','600'])
        background=getattr(subprocess,'CREATE_NO_WINDOW',0)
        run([RUNTIME,'tools/vm_runtime.py','verify'],creationflags=background)
        child=subprocess.Popen(board,creationflags=background) if args.mode=='start' else None
        try:
            if child:
                time.sleep(.8)
                if child.poll() is not None:raise RuntimeError('dashboard failed to start, check port')
            try:
                run([RUNTIME,'-X','faulthandler','-X','utf8','-u','tools/auto_task_daemon.py'],
                    creationflags=background)
            except subprocess.CalledProcessError as error:
                print(f'daemon exit: {error.returncode} (0x{error.returncode & 0xffffffff:08X})',file=sys.stderr,flush=True)
                raise
        finally:
            if child and child.poll() is None:
                child.terminate()
                child.wait()

if __name__=='__main__':
    main()
