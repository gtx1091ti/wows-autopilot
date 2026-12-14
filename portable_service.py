"""One-time, per-user enable/disable for the Windows standalone edition."""
import json
import hashlib
import os
import shutil
import tempfile
from pathlib import Path
import subprocess
import sys
import time
import winreg

ROOT = Path(__file__).resolve().parent
PYTHON = ROOT / '.venv-runtime/Scripts/python.exe'
SCRIPT = ROOT / 'portable_service.py'
RUN = r'Software\Microsoft\Windows\CurrentVersion\Run'
NAME = 'WoWS Autopilot'
STATUS = ROOT / 'output/auto-task-status.json'


def command():
    return [str(PYTHON.with_name('pythonw.exe')), '-B', str(SCRIPT), 'start']


def enabled(key):
    try:
        return winreg.QueryValueEx(key, NAME)[0]
    except FileNotFoundError:
        return None


def start():
    import errno
    import msvcrt
    # Both logons execute the same HKCU Run entry. Reserve the log writer
    # before opening portable-service.log with 'wb'. solver.py and the updater
    # lock one byte at EOF. This adjacent byte is only for the wrapper.
    (ROOT/'output').mkdir(exist_ok=True)
    with (ROOT/'output/service.lock').open('a+b') as handle:
        handle.seek(1, os.SEEK_END)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EDEADLK):
                return 0
            raise
        return _start_owner()


def _start_owner():
    import traceback
    from wows_autopilot.error_log import record
    path = ROOT/'output/portable-service.log'
    try:
        with path.open('wb') as log:
            code = subprocess.call([PYTHON, '-B', '-X', 'utf8', 'solver.py', 'start'], cwd=ROOT, stdout=log,
                                   stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
    except Exception:
        record(ROOT,'service_start',traceback.format_exc())
        raise
    if code:
        record(ROOT,'service_exit',source=path,code=code)
    return code


def update():
    # Launch outside the tree that the installer must be able to rename.
    cache = Path(os.environ['LOCALAPPDATA'])/'WoWSAutopilot'/'Updater'
    cache.mkdir(parents=True,exist_ok=True)
    binary = (ROOT/'updater.bin').read_bytes()
    expected = json.loads((ROOT/'vm-runtime-manifest.json').read_bytes())['files']['updater.bin']
    if hashlib.sha256(binary).hexdigest()!=expected:
        raise ValueError('Updater damaged. Download the standalone updater.')
    target = cache/'WoWS-Autopilot-Update.exe'
    if not target.is_file() or target.read_bytes()!=binary:
        with tempfile.NamedTemporaryFile(dir=cache,delete=False) as handle:
            handle.write(binary)
        try:
            Path(handle.name).replace(target)
        finally:
            Path(handle.name).unlink(missing_ok=True)
    subprocess.Popen([target,ROOT.parent],cwd=cache)


def repair():
    if not supported(ROOT.parent):
        raise RuntimeError('Incompatible client')
    if b'worldofwarships64.exe' in subprocess.check_output(['tasklist','/fo','csv']).lower():
        raise RuntimeError('Exit the game before repairing')
    enable()


def enable():
    from solver import configure_mods
    value = subprocess.list2cmdline(command())
    if len(value) > 259:
        raise ValueError('Game location exceeds the Windows Run command length limit')
    subprocess.run([PYTHON, '-B', 'solver.py', 'verify'], cwd=ROOT, check=True)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as key:
        if enabled(key) not in (None, value):
            raise RuntimeError('Disable the previous WoWS Autopilot installation first')
        configure_mods(ROOT.parent)
        if ready():
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, value)
            return
        since = time.time()
        process = subprocess.Popen(command(), cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW)
        for _ in range(180):
            if process.poll() is not None:
                break
            if ready(since):
                winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, value)
                return
            time.sleep(.5)
    raise RuntimeError('Service failed to report ready. Check WoWSAutopilot/output/portable-service.log')


def ready(since=0):
    try:
        if STATUS.stat().st_mtime < since:
            return False
        state = json.loads(STATUS.read_bytes())
        pid = state.get('daemon_pid')
        if type(pid) is not int or pid <= 0:
            return False
        # An idle port produces no status changes. Match the actual runtime
        # executable so an old status or a reused PID cannot claim readiness.
        from tools.auto_task_daemon import process_path
        from wows_autopilot.windows_session import local_process
        if not local_process(pid):
            return False
        executable = process_path(pid)
        if not executable or Path(executable) != PYTHON:
            return False
        import urllib.request
        with urllib.request.urlopen('http://127.0.0.1:8766/battles',timeout=1) as response:
            return isinstance(json.load(response), list)
    except (OSError, ValueError):
        return False


def disable():
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as key:
        if enabled(key) == subprocess.list2cmdline(command()):
            winreg.DeleteValue(key, NAME)
    print('Login startup disabled for this folder. Sign out to close the current service.')


def supported(game):
    from solver import BUILD
    return (game/'bin'/BUILD/'bin64/WorldOfWarships64.exe').is_file()


def locate_game(args):
    if args:
        if len(args) != 1 or not supported(Path(args[0])):
            raise ValueError('Expected one supported World of Warships folder')
        return Path(args[0]).resolve()
    for folder in (ROOT.parent, ROOT.parent.parent):
        if supported(folder):
            return folder
    candidates = set()
    import ctypes
    for drive in 'CDEFGHIJKLMNOPQRSTUVWXYZ':
        base = Path(drive + ':/')
        if ctypes.windll.kernel32.GetDriveTypeW(str(base)) != 3:
            continue
        for directory in ('Games','', 'Program Files (x86)/Steam/steamapps/common',
                          'SteamLibrary/steamapps/common'):
            for name in ('World_of_Warships','World of Warships','World_of_Warships_ASIA',
                         'World_of_Warships_EU','World_of_Warships_NA'):
                game = base/directory/name
                if supported(game):
                    candidates.add(game.resolve())
    if len(candidates) == 1:
        return candidates.pop()
    picker = """Add-Type -AssemblyName System.Windows.Forms
$dialog=New-Object System.Windows.Forms.FolderBrowserDialog
$dialog.Description='Select the World of Warships folder containing bin'
$dialog.ShowNewFolderButton=$false
[Console]::OutputEncoding=[Text.Encoding]::UTF8
if ($dialog.ShowDialog() -eq 'OK') { $dialog.SelectedPath }"""
    path = subprocess.check_output(['powershell.exe','-NoProfile','-STA','-Command',picker],
                                   encoding='utf-8-sig').strip()
    if not path or not supported(Path(path)):
        raise ValueError('No compatible client selected')
    return Path(path).resolve()


def stop_for_update(target):
    import msvcrt
    from solver import write
    status = target/'output/auto-task-status.json'
    with (target/'output/service.lock').open('a+b') as lock:
        for attempt in range(50):
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                return
            except OSError:
                if attempt == 0:
                    state = json.loads(status.read_bytes())
                    if state.get('task') or state.get('run_pid') or not state.get('daemon_pid'):
                        raise RuntimeError('Close the running task or sign out before updating')
                    write(target/'output/installer-stop.json',
                          json.dumps({'pid':state['daemon_pid']}).encode())
                time.sleep(.2)
    raise RuntimeError('The current service is still running')


def move_idle_install(target, previous):
    # The service lock is released before the Windows interpreter and its
    # launcher have both finished closing handles inside this directory.
    deadline = time.monotonic() + 15
    while True:
        try:
            target.rename(previous)
            return
        except PermissionError as error:
            if error.winerror not in (5, 32, 33) or time.monotonic() >= deadline:
                raise
            time.sleep(.25)


def install_inside(target):
    """A protected game root cannot host staging or a sibling backup.
    Move only entries in the dedicated product folder, on the same volume.
    """
    if not target.is_dir() or target.is_symlink() or target.is_junction():
        raise ValueError('Expected a dedicated installation folder')
    existing = (target/'portable_service.py').is_file()
    if not existing and any(target.iterdir()):
        raise FileExistsError(target)
    backup_root = target/'install-backups'
    if backup_root.is_symlink() or backup_root.is_junction():
        raise ValueError('Invalid backup folder')
    with tempfile.TemporaryDirectory(dir=target,prefix='.wows-stage-') as tmp:
        work = Path(tmp)
        stage = work/'new'
        shutil.copytree(ROOT,stage,ignore=shutil.ignore_patterns('__pycache__'))
        if (stage/'install-backups').exists():
            raise ValueError('Unexpected backup in package')
        if existing:
            (target/'output').mkdir(exist_ok=True)
            stop_for_update(target)
        backup = backup_root/('version-'+str(time.time_ns()))
        moved, installed = [], []
        try:
            if existing:
                backup.mkdir(parents=True)
                for item in list(target.iterdir()):
                    if item not in (work,backup_root):
                        move_idle_install(item,backup/item.name)
                        moved.append(item.name)
            for item in list(stage.iterdir()):
                item.rename(target/item.name)
                installed.append(item.name)
            subprocess.run([target/PYTHON.relative_to(ROOT),'-B','portable_service.py','enable'],
                           cwd=target, check=True)
        except BaseException:
            for name in reversed(installed):
                move_idle_install(target/name,stage/name)
            for name in reversed(moved):
                (backup/name).rename(target/name)
            raise


def install(game):
    target = game/'WoWSAutopilot'
    print('Installing WoWS Autopilot in', target, flush=True)
    if b'worldofwarships64.exe' in subprocess.check_output(['tasklist','/fo','csv']).lower():
        raise RuntimeError('Exit the game before installation')
    if target == ROOT:
        enable()
        return
    if ROOT.is_relative_to(target) or target.is_relative_to(ROOT):
        raise ValueError('Extract the installer outside the installation directory')
    if os.environ.pop('WOWS_INSTALL_INSIDE', None) == '1':
        return install_inside(target)
    if target.exists():
        if target.is_symlink() or target.is_junction() or not (target/'portable_service.py').is_file():
            raise FileExistsError(target)
        (target/'output').mkdir(exist_ok=True)
    previous = None
    with tempfile.TemporaryDirectory(dir=game,prefix='WoWS-install-') as tmp:
        stage = Path(tmp)/target.name
        shutil.copytree(ROOT,stage,ignore=shutil.ignore_patterns('__pycache__'))
        if target.exists():
            stop_for_update(target)
            previous = game/('WoWSAutopilot-backup-'+str(time.time_ns()))
            move_idle_install(target, previous)
        try:
            stage.rename(target)
            subprocess.run([target/PYTHON.relative_to(ROOT),'-B','portable_service.py','enable'],
                           cwd=target, check=True)
        except BaseException:
            if previous and not stage.exists():
                target.rename(stage)
            if previous:
                previous.rename(target)
            raise



if __name__ == '__main__':
    mode = sys.argv[1]
    if mode == 'install':
        install(locate_game(sys.argv[2:]))
    elif mode == 'update':
        update()
    elif mode == 'start':
        sys.exit(start())
    elif mode == 'repair':
        repair()
    elif mode == 'enable':
        enable()
        print('WoWS Autopilot enabled for this Windows user. Dashboard: http://127.0.0.1:8766')
    elif mode == 'disable':
        disable()
    else:
        raise ValueError(mode)
