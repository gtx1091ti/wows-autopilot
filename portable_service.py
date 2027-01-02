"""One-time, per-user enable/disable for the Windows standalone edition."""
from contextlib import contextmanager
import json
import hashlib
import os
import re
import stat
import shutil
import tempfile
from pathlib import Path
import subprocess
import sys
import time
import uuid
import winreg

ROOT = Path(__file__).resolve().parent
PYTHON = ROOT / '.venv-runtime/Scripts/python.exe'
SCRIPT = ROOT / 'portable_service.py'
RUN = r'Software\Microsoft\Windows\CurrentVersion\Run'
NAME = 'WoWS Autopilot'
STATUS = ROOT / 'output/auto-task-status.json'


def command():
    return [str(PYTHON.with_name('pythonw.exe')), '-B', str(SCRIPT), 'start']


class StartupConflict(RuntimeError):
    """Do not replace a different or ambiguous per-user startup command."""


class MigrationCancelled(StartupConflict):
    pass


def enabled(key):
    try:
        data, kind = winreg.QueryValueEx(key, NAME)
    except FileNotFoundError:
        return None
    if kind != winreg.REG_SZ or not isinstance(data, str):
        raise StartupConflict('同名登录启动项的类型无法识别，已保留原值。请核对当前用户的 WoWS Autopilot 启动项。')
    return data


def read_startup():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as key:
            return enabled(key)
    except FileNotFoundError:
        return None


# Only recognize the two absolute paths and literal arguments emitted by
# command(). Never evaluate registry text, expand variables or run an old file.
_PATH_ARG = r'(?:"([^"\r\n]+)"|([^\s"]+))'
_STARTUP = re.compile(_PATH_ARG + r'[ \t]+-B[ \t]+' + _PATH_ARG + r'[ \t]+start[ \t]*')


def startup_root(value):
    match = _STARTUP.fullmatch(value)
    if match:
        paths = []
        for text in (match[1] or match[2], match[3] or match[4]):
            if (not re.match(r'^[a-zA-Z]:[\\/]', text) or
                    re.search(r'[<>:"|?*\x00-\x1f]', text[2:]) or
                    any(not p or p.endswith(('.', ' ')) for p in re.split(r'[\\/]', text[3:]))):
                break
            paths.append(Path(text))
        if len(paths) == 2:
            exe, script = paths
            root = script.parent
            if (root.name.casefold() == 'wowsautopilot' and script.name.casefold() == 'portable_service.py'
                    and exe == root / '.venv-runtime/Scripts/pythonw.exe'):
                return root
    raise StartupConflict('同名登录启动项与已知安装格式不符，已保留原值。请核对当前用户的 WoWS Autopilot 启动项。')


def local_install_present(root):
    """Only a proven missing launcher on an accessible local disk is stale."""
    import ctypes
    if ctypes.windll.kernel32.GetDriveTypeW(root.anchor) != 3:
        raise StartupConflict('无法核实原安装所在磁盘，请先连接并检查该磁盘。原目录 ' + str(root))
    try:
        os.stat(root.anchor)
        for path in (root / 'portable_service.py', root / '.venv-runtime/Scripts/pythonw.exe'):
            for part in (*reversed(path.parents), path):
                try:
                    info = part.lstat()
                except FileNotFoundError:
                    return False
                if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    raise StartupConflict('原安装路径包含链接，已保留原启动项。请先核对 ' + str(part))
            if not stat.S_ISREG(info.st_mode):
                raise StartupConflict('原启动文件类型异常，已保留启动项。请核对 ' + str(path))
    except OSError as exc:
        raise StartupConflict('无法检查原安装目录，已保留启动项。请检查磁盘和权限 ' + str(root)) from exc
    return True


def confirm_migration(previous, target):
    import ctypes
    question = ('检测到另一份可用安装。\n\n原目录  ' + str(previous) + '\n新目录  ' + str(target)
                + '\n\n是否将当前用户的登录值守迁移到新目录？\n'
                '会请求旧版空闲服务退出。旧目录、设置与回放将保留在原处。')
    # Yes/No with No as the default. A closed or unavailable prompt cannot authorize a switch.
    return ctypes.windll.user32.MessageBoxW(None, question, NAME, 0x04 | 0x20 | 0x100 | 0x10000) == 6


def review_startup(target, expected=None):
    """Bind the parent's decision to the exact value, destination and presence check."""
    target = target.resolve()
    value = read_startup()
    previous = startup_root(value) if value is not None else None
    other = previous if previous and previous != target else None
    present = bool(other and local_install_present(other))
    stamp = hashlib.sha256(json.dumps([value, str(target), present]).encode()).hexdigest()
    if expected is not None:
        if expected != stamp:
            raise StartupConflict('安装期间登录启动项或原目录状态已改变。未覆盖启动项，请重试。')
    elif present and not confirm_migration(other, target):
        raise MigrationCancelled('已取消迁移，原登录启动项保持不变。')
    return value, other if present else None, stamp


def commit_startup(original, desired):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as key:
        current = enabled(key)
        if current == desired:
            return
        if current != original:
            raise StartupConflict('启动项在安装期间发生变化，已保留新值。请检查后重试。')
        winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, desired)


# Task Scheduler runs a short, non-elevated check independently of HKCU Run.
# Pass paths as data. Neither the game mod nor its files supply executable code.
_WAKE_SETUP = r"""
$ErrorActionPreference = 'Stop'
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$name = 'WoWS Autopilot Game Wake ' + $sid
$source = 'WoWSAutopilot.GameWake.v1'
$svc = New-Object -ComObject Schedule.Service
$svc.Connect()
$folder = $svc.GetFolder('\')
$old = $null
try { $old = $folder.GetTask($name) }
catch { if ($_.Exception.HResult -ne -2147024894) { throw } }
if ($old -and $old.Definition.RegistrationInfo.Source -ne $source) { throw 'Unrelated task name conflict' }
if ($env:WOWS_WAKE_MODE -eq 'remove') {
    if ($old -and $old.Definition.Actions.Item(1).Path -eq $env:WOWS_WAKE_EXE) {
        $folder.DeleteTask($name, 0)
    }
    exit 0
}
$t = $svc.NewTask(0)
$t.RegistrationInfo.Source = $source
$t.RegistrationInfo.Description = 'Start the installed local duty service only if World of Warships is open and the service is absent.'
$t.Principal.UserId = $sid
$t.Principal.LogonType = 3
$t.Principal.RunLevel = 0
$t.Settings.DisallowStartIfOnBatteries = $false
$t.Settings.StopIfGoingOnBatteries = $false
$t.Settings.ExecutionTimeLimit = 'PT0S'
$t.Settings.MultipleInstances = 2
$t.Settings.StartWhenAvailable = $true
$timer = $t.Triggers.Create(1)
$timer.StartBoundary = (Get-Date).AddSeconds(10).ToString('yyyy-MM-ddTHH:mm:ss')
$timer.Repetition.Interval = 'PT1M'
$a = $t.Actions.Create(0)
$a.Path = $env:WOWS_WAKE_EXE
$a.Arguments = '-B portable_service.py wake'
$a.WorkingDirectory = $env:WOWS_WAKE_ROOT
$null = $folder.RegisterTaskDefinition($name, $t, 6, $sid, $null, 3)
"""


def configure_wake(remove=False):
    from wows_autopilot.error_log import startup
    mode = 'remove' if remove else 'install'
    shell = Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    try:
        subprocess.run([shell, '-NoProfile', '-NonInteractive', '-Command', _WAKE_SETUP],
                       env=dict(os.environ, WOWS_WAKE_ROOT=str(ROOT), WOWS_WAKE_EXE=command()[0],
                                WOWS_WAKE_MODE=mode), creationflags=subprocess.CREATE_NO_WINDOW,
                       capture_output=True, check=True, timeout=25)
    except (OSError, subprocess.SubprocessError) as exc:
        # Keep normal login working on machines with Task Scheduler disabled.
        detail = (getattr(exc, 'stderr', None) or b'')[:500].decode('mbcs', 'replace')
        startup(ROOT, 'game_wake_setup_failed', mode=mode, reason=detail or type(exc).__name__)
        return False
    startup(ROOT, 'game_wake_configured', mode=mode)
    return True


def wake_client():
    from wows_autopilot.client_data.profile import build
    BUILD=build()
    from wows_autopilot.windows_session import local_game_pid, process_start_ns
    data = subprocess.check_output(['tasklist', '/fi', 'IMAGENAME eq WorldOfWarships64.exe',
                                    '/fo', 'csv', '/nh'], creationflags=subprocess.CREATE_NO_WINDOW,
                                   timeout=5)
    pid = local_game_pid(data.decode('mbcs', errors='replace'))
    if not pid:
        return None
    from tools.auto_task_daemon import process_path
    born = process_start_ns(pid)
    path = process_path(pid)
    if (born and path and Path(path) == ROOT.parent/'bin'/BUILD/'bin64/WorldOfWarships64.exe'
            and process_start_ns(pid) == born):
        return pid, born
    return None


def wake():
    from wows_autopilot.error_log import startup
    import msvcrt
    try:
        # No game scan or heavy imports while the normal supervisor owns byte 0.
        with (ROOT/'output/service.lock').open('a+b') as lock:
            lock.seek(0, os.SEEK_END)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except PermissionError:
                return 0
        if not wake_enabled():
            return 0
        client = wake_client()
        if not client:
            return 0
        return start(client)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        startup(ROOT, 'game_wake_skipped', reason=repr(exc))
        return 1


def wake_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WAKE_KEY) as key:
            folder, kind = winreg.QueryValueEx(key, 'GameWakeRoot')
    except FileNotFoundError:
        return False
    value = read_startup()
    return (kind == winreg.REG_SZ and Path(folder) == ROOT
            and (value is None or startup_root(value) == ROOT))


WAKE_KEY = r'Software\WoWSAutopilot'


def register_wake():
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, WAKE_KEY) as key:
        winreg.SetValueEx(key, 'GameWakeRoot', 0, winreg.REG_SZ, str(ROOT))
    configure_wake()


def unregister_wake():
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, WAKE_KEY) as key:
        try:
            folder, kind = winreg.QueryValueEx(key, 'GameWakeRoot')
            if kind == winreg.REG_SZ and Path(folder) == ROOT:
                winreg.DeleteValue(key, 'GameWakeRoot')
        except FileNotFoundError:
            pass
    configure_wake(remove=True)


def start(client=None):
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
        if client is not None:
            with (ROOT/'output/service.lock').open('a+b') as solver_lock:
                solver_lock.seek(0, os.SEEK_END)
                try:
                    msvcrt.locking(solver_lock.fileno(), msvcrt.LK_NBLCK, 1)
                except PermissionError:
                    return 0
            if not wake_enabled() or wake_client() != client:
                return 0
            from wows_autopilot.error_log import startup
            startup(ROOT, 'game_wake', game_pid=client[0])
        return _start_owner()


def _start_owner():
    import traceback
    from wows_autopilot.error_log import record, startup
    startup(ROOT,'service_starting')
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


def folder_access(path):
    """Return the folder's access entries without their inherited marks."""
    import ctypes
    from ctypes import wintypes
    advapi = ctypes.WinDLL('advapi32')
    free = ctypes.WinDLL('kernel32').LocalFree
    free.argtypes = [ctypes.c_void_p]
    read = advapi.GetNamedSecurityInfoW
    read.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD] + [ctypes.c_void_p]*5
    convert = advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW
    convert.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
    descriptor, text = ctypes.c_void_p(), ctypes.c_void_p()
    # SE_FILE_OBJECT and DACL_SECURITY_INFORMATION
    if read(str(path), 1, 4, None, None, None, None, ctypes.byref(descriptor)):
        return None
    try:
        if not convert(descriptor, 1, 4, ctypes.byref(text), None):
            return None
        try:
            entries = re.findall(r'\(([^)]*)\)', ctypes.wstring_at(text))
        finally:
            free(text)
    finally:
        free(descriptor)
    return {tuple(f.replace('ID', '') if i == 1 else f for i, f in enumerate(entry.split(';')))
            for entry in entries}


# What tempfile gives a new folder: SYSTEM, Administrators and the owner only.
_PRIVATE = {('A', 'OICI', 'FA', '', '', who) for who in ('SY', 'BA', 'OW')}


def restore_access(folder):
    """Undo the private permissions carried over by installers up to 1.1.3.

    An elevated update leaves files owned by Administrators there, so the
    login entry, the wake task and Start.cmd are all denied after a restart.
    Any other permissions are the user's own and stay unchanged.
    """
    if folder_access(folder) != _PRIVATE or folder_access(folder.parent) in (None, _PRIVATE):
        return False
    from wows_autopilot.error_log import startup
    tool = Path(os.environ['SystemRoot'])/'System32/icacls.exe'
    # Resetting the root also refreshes the inherited entries below it.
    result = subprocess.run([tool, str(folder), '/reset', '/q'], capture_output=True,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    restored = folder_access(folder) != _PRIVATE
    startup(folder, 'folder_access', restored=restored, code=result.returncode)
    return restored


def enable(expected=None):
    from wows_autopilot.client_data import migration,profile
    if not profile.local_required(ROOT):
        return _enable(expected)
    os.environ['WOWS_GAME_ROOT']=str(ROOT.parent)
    os.environ['NUMBA_CACHE_DIR']=str(profile.local_path(ROOT,'kernels'))
    def progress(label):
        print('CLIENT_CHECK '+label,flush=True)
    try:
        if b'worldofwarships64.exe' in subprocess.check_output(['tasklist','/fo','csv']).lower():
            raise RuntimeError('Exit the game before migrating')
        _,_,approved=review_startup(ROOT,expected)
        stop_for_update(ROOT)
        with migration.activate(ROOT.parent,ROOT,progress=progress) as check:
            if b'worldofwarships64.exe' in subprocess.check_output(['tasklist','/fo','csv']).lower():
                raise RuntimeError('检查期间客户端已启动，请关闭游戏后重试')
            previous=check.get('previous_build') or migration.previous_client(ROOT.parent,check['build'])
            mode,settings=migration.migration_settings(ROOT.parent,check['build'],previous,
                os.environ.get('WOWS_INSTALL_TASK_PANEL') or None)
            if mode:os.environ['WOWS_INSTALL_TASK_PANEL']=mode
            progress('舰船和地图检查通过，正在注册组件')
            return _enable(approved,settings,migration.migration_record(ROOT.parent,check['build'],previous))
    except Exception as error:
        print('CLIENT_CHECK_ERROR '+str(error)[:360],file=sys.stderr,flush=True)
        raise


def _enable(expected=None,*carried):
    from solver import configure_mods
    restore_access(ROOT)
    value = subprocess.list2cmdline(command())
    if len(value) > 259:
        raise ValueError('Game location exceeds the Windows Run command length limit')
    original, previous, stamp = review_startup(ROOT, expected)
    subprocess.run([PYTHON, '-B', 'solver.py', 'verify'], cwd=ROOT, check=True)
    review_startup(ROOT, stamp)
    if previous:
        stop_for_update(previous, migrating=True)
    configure_mods(ROOT.parent)
    for target,saved in filter(None,carried):
        from wows_autopilot.client_data.profile import atomic
        if not target.exists():atomic(target,saved)
    if ready():
        commit_startup(original, value)
        register_wake()
        return
    since = time.time()
    process = subprocess.Popen(command(), cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW)
    for _ in range(180):
        if process.poll() is not None:
            break
        if ready(since):
            try:
                commit_startup(original, value)
                register_wake()
            except Exception:
                stop_for_update(ROOT)
                raise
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
        # The board has its own retry loop. Its port is not a service identity.
        return True
    except (OSError, ValueError):
        return False


def disable():
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as key:
        current = enabled(key)
        if current is not None:
            if startup_root(current) != ROOT:
                raise StartupConflict('登录启动项指向另一份安装，未修改。请从对应的旧目录运行 Disable.cmd。')
            winreg.DeleteValue(key, NAME)
    unregister_wake()
    print('Login startup disabled for this folder. Sign out to close the current service.')


def supported(game):
    from wows_autopilot.client_data.migration import requested
    try:
        return bool(requested(game,ROOT))
    except (ValueError,OSError):
        return False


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


def stop_for_update(target, *, migrating=False):
    import msvcrt
    from solver import write
    status = target/'output/auto-task-status.json'
    path = target/'output/service.lock'
    if migrating:
        for entry in (path.parent, path, status):
            try:
                if entry.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    raise StartupConflict('原服务状态路径包含链接，请先退出旧版再迁移。')
            except FileNotFoundError:
                if entry != status:
                    return
    with path.open('r+b' if migrating else 'a+b') as lock:
        lock.seek(0, os.SEEK_END)
        for attempt in range(50):
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                return
            except OSError:
                if attempt == 0:
                    state = json.loads(status.read_bytes())
                    if state.get('task') or state.get('run_pid') or not state.get('daemon_pid'):
                        raise RuntimeError('Close the running task or sign out before updating')
                    if migrating:
                        from tools.auto_task_daemon import process_path
                        from wows_autopilot.windows_session import local_process
                        pid = state['daemon_pid']
                        active = process_path(pid) if type(pid) is int and pid > 0 and local_process(pid) else None
                        if not active or Path(active) != target/'.venv-runtime/Scripts/python.exe':
                            raise StartupConflict('无法核实原值守进程，请先退出旧版再迁移。')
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


def activate_install(target, review):
    args = [target/PYTHON.relative_to(ROOT), '-B', 'portable_service.py', 'enable']
    if review is not None:
        args.append(review)
    subprocess.run(args, cwd=target, check=True)


@contextmanager
def staging(parent, prefix):
    """Work folder whose contents can be renamed into the installation.

    tempfile makes its folders private, and a rename keeps those permissions.
    A plain folder inherits the game's permissions like any other file there.
    """
    path = Path(parent)/(prefix+uuid.uuid4().hex)
    path.mkdir()

    def unlock(remove, name, _):
        os.chmod(name, stat.S_IWRITE)
        remove(name)

    try:
        yield path
    finally:
        shutil.rmtree(path, onexc=unlock)


def install_inside(target, review=None):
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
    with staging(target,'.wows-stage-') as work:
        stage = work/'new'
        shutil.copytree(ROOT,stage,ignore=shutil.ignore_patterns('__pycache__'))
        if (stage/'install-backups').exists():
            raise ValueError('Unexpected backup in package')
        if existing:
            (target/'output').mkdir(exist_ok=True)
            stop_for_update(target)
            from wows_autopilot.client_data.migration import copy_cache
            copy_cache(target,stage)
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
            activate_install(target, review)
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
    _, _, review = review_startup(target)
    if os.environ.pop('WOWS_INSTALL_INSIDE', None) == '1':
        return install_inside(target, review)
    if target.exists():
        if target.is_symlink() or target.is_junction() or not (target/'portable_service.py').is_file():
            raise FileExistsError(target)
        (target/'output').mkdir(exist_ok=True)
    previous = None
    with staging(game,'WoWS-install-') as work:
        stage = work/target.name
        shutil.copytree(ROOT,stage,ignore=shutil.ignore_patterns('__pycache__'))
        if target.exists():
            stop_for_update(target)
            from wows_autopilot.client_data.migration import copy_cache
            copy_cache(target,stage)
            previous = game/('WoWSAutopilot-backup-'+str(time.time_ns()))
            move_idle_install(target, previous)
        try:
            stage.rename(target)
            activate_install(target, review)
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
    elif mode == 'wake':
        sys.exit(wake())
    elif mode == 'start':
        sys.exit(start())
    elif mode == 'repair':
        repair()
    elif mode == 'enable':
        enable(sys.argv[2] if len(sys.argv) == 3 else None)
        print('WoWS Autopilot enabled for this Windows user. Dashboard: http://127.0.0.1:8766')
    elif mode == 'disable':
        disable()
    else:
        raise ValueError(mode)
