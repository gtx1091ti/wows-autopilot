"""Self-contained Windows launcher. The optional game wake task starts the same local service."""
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

def configure_mods(game, *, control_mode=None):
    from wows_autopilot.client_data.profile import build as active_build
    build=game/'bin'/active_build()
    if not (build/'bin64/WorldOfWarships64.exe').is_file():raise ValueError('unsupported client build or game root')
    if control_mode is None:
        control_mode=os.environ.pop('WOWS_INSTALL_TASK_PANEL',None) or None
    install_mod_files(build/'res_mods',control_mode=control_mode)


CONTROL_FILE='PnFMods/AutoTask/control-mode.json'
UI_ENTRIES=(('xmlfile','../unbound/mods/AutoTask/port.xml'),('swffile','../unbound/flash/AutoTaskPort.swf'))


FOCUS_ENTRIES=(('xmlfile','../unbound/mods/AutoTask/input.xml'),('swffile','../unbound/flash/AutoTaskInput.swf'))


def installed_mode(base):
    p=base/CONTROL_FILE
    if not p.exists():return 'internal'
    saved=json.loads(p.read_bytes())
    if saved.get('schema')!=1 or saved.get('mode') not in ('internal','external'):
        raise ValueError('invalid control mode')
    return saved['mode']


def install_mod_files(base, *, backup_existing=True, control_mode=None):
    settings=base/'gui/uss_settings.xml'
    src=ROOT/'sandbox'
    mode=installed_mode(base) if control_mode is None else control_mode
    if mode not in ('internal','external'):raise ValueError('unknown control mode')
    files={'PnFMods/TelemetryProbe/Main.py':(src/'TelemetryProbe/Main.py').read_bytes(),
           'PnFMods/AutoTask/Main.py':(src/'AutoTask/Main.py').read_bytes(),
           'PnFMods/AutoTask/AutoTaskResearch.py':(src/'AutoTask/AutoTaskResearch.py').read_bytes()}
    from wows_autopilot.key_settings import settings_files
    files.update(settings_files(base))
    from wows_autopilot.native_carousel import selection_files
    files.update(selection_files(base,mode))
    from wows_autopilot.container_page import page_files
    files.update(page_files(base, src/'AutoTask/daily_containers.js'))
    observer=src/'PortObserver/Main.py'
    if observer.is_file():
        files['PnFMods/PortObserver/Main.py']=observer.read_bytes()
    if mode=='internal':
        for p in (src/'AutoTask/gui').rglob('*'):
            if p.is_file():files[p.relative_to(src/'AutoTask').as_posix()]=p.read_bytes()
        files['gui/uss_settings.xml']=merged_settings(settings)
    else:
        if settings.exists():
            data=settings.read_bytes()
            # The external entry never loads the plan panel.
            if b'AutoTask' in data:
                files['gui/uss_settings.xml']=without_task_ui(data)
        for name in ('gui/unbound/mods/AutoTask/port.xml','gui/unbound/flash/AutoTaskPort.swf'):
            p=base/name
            if p.is_file() and p.resolve().is_relative_to(base.resolve()) and p.read_bytes()==(src/'AutoTask'/name).read_bytes():
                files[name]=None
    # The input bridge operates in both modes. It only applies to this
    # client's actual GUI package, never to an unbound staging directory.
    if (base.parent/'idx/gui.idx').is_file():
        for tag,entry in FOCUS_ENTRIES:
            files['gui/'+entry[3:]]=(src/'AutoTask/focus'/Path(entry).name).read_bytes()
        files['gui/uss_settings.xml']=merged_settings(settings,FOCUS_ENTRIES,files.get('gui/uss_settings.xml'))
    if control_mode is not None:
        files[CONTROL_FILE]=json.dumps(dict(schema=1,mode=mode)).encode('ascii')
    install_probe_files(base,files,src,backup_existing)


def without_task_ui(data):
    """Remove only this product's registrations, preserving foreign bytes and comments."""
    import re
    doc=ET.fromstring(data)
    mods=doc.findall('mods')
    if len(mods)!=1:raise ValueError('unexpected uss_settings.xml layout')
    names=set(UI_ENTRIES)
    count=sum((e.tag,(e.text or '').strip()) in names for e in mods[0])
    if not count:return data
    parts=re.split(rb'(<!--.*?-->|<!\[CDATA\[.*?\]\]>)',data,flags=re.S)
    for i in range(0,len(parts),2):
        for tag,name in UI_ENTRIES:
            t=tag.encode('ascii')
            pattern=rb'<'+t+rb'>\s*'+re.escape(name.encode('ascii'))+rb'\s*</'+t+rb'>'
            parts[i],removed=re.subn(pattern,b'',parts[i])
            count-=removed
    result=b''.join(parts)
    if count or any((e.tag,(e.text or '').strip()) in names for e in ET.fromstring(result).find('mods')):
        raise ValueError('ambiguous AutoTask GUI registration')
    return result


def merged_settings(settings,entries=UI_ENTRIES,old=None):
    if old is None:old=settings.read_bytes() if settings.exists() else DEFAULT_USS
    text=old.decode('utf-8-sig')
    doc=ET.fromstring(text)
    mods=doc.find('mods')
    if mods is None:raise ValueError('unexpected uss_settings.xml layout')
    if not len(mods) and '</mods>' not in text:
        import re
        text=re.sub(r'<mods\s*/>', '<mods></mods>',text,count=1)
    if text.count('</mods>')!=1:raise ValueError('unexpected uss_settings.xml layout')
    for tag,value in entries:
        if value not in [(v.text or '').strip() for v in mods.findall(tag)]:
            text=text.replace('</mods>',f'<{tag}>{value}</{tag}></mods>')
    ET.fromstring(text)
    return text.encode('utf-8-sig' if old.startswith(b'\xef\xbb\xbf') else 'utf8')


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
        if not path.exists():
            if data is not None:before[key]=None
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
            if files[key] is None:
                if (base/key).read_bytes()!=before[key]:raise ValueError('mod file changed during switch')
                (base/key).unlink()
            else:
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
    from wows_autopilot.client_data.profile import local_required,build
    if local_required(ROOT):
        run([RUNTIME,'-m','wows_autopilot.client_data.migration',str(game)])
    configure_mods(game)
    write(CONFIG,json.dumps({'game':str(game),'build':build()},ensure_ascii=False).encode('utf8'))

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
    parser.add_argument('--control-mode',choices=('internal','external'))
    parser.add_argument('--listen',default='127.0.0.1')
    parser.add_argument('--port',type=int,default=8766)
    args=parser.parse_args()
    from wows_autopilot.client_data.profile import build,local_required,read_profile
    from wows_autopilot.client_data.migration import latest
    if args.mode not in ('setup','verify','board') and local_required(ROOT):
        info=read_profile(ROOT,required=True)
        if (ROOT/'node.exe').is_file() and latest(ROOT.parent)!=info['build']:
            raise ValueError('游戏已更新，请先在启动器确认迁移')
    if args.control_mode:
        if args.mode!='start' or not (ROOT/'node.exe').is_file():
            parser.error('control mode requires an installed portable copy')
        if b'worldofwarships64.exe' in subprocess.check_output(['tasklist','/fo','csv']).lower():
            raise RuntimeError('请退出游戏后切换控制入口')
        return configure_mods(ROOT.parent,control_mode=args.control_mode)
    if args.mode=='setup':
        if not args.game:parser.error('--game required')
        return setup(args.game)
    if (ROOT/'node.exe').is_file():
        os.environ['PATH']=str(ROOT)+os.pathsep+os.environ.get('PATH','')
        game=ROOT.parent
        if args.mode!='verify' and not (game/'bin'/build()/'bin64/WorldOfWarships64.exe').is_file():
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
        daemon=[RUNTIME,'-X','faulthandler','-X','utf8','-u','tools/auto_task_daemon.py']
        if args.mode=='daemon':
            return run(daemon,creationflags=background)
        from wows_autopilot.service_guard import supervise, own_children
        own_children()
        supervise(ROOT,daemon,board,background)


if __name__=='__main__':
    main()
