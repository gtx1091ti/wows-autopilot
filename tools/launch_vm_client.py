"""Guest-only WGC startup and verified port return. Never starts a match."""
import argparse,ctypes as C,sys,json,os,time,subprocess
from ctypes import wintypes as W
from pathlib import Path,PureWindowsPath
ROOT=Path(__file__).resolve().parents[1]
GAME=Path(os.environ.get('WOWS_GAME_ROOT','C:/Games/World_of_Warships'))
PROBE=GAME/'bin/13699633/res_mods/PnFMods/TelemetryProbe'


def configure_guest():
    global user,process_path,game_window,physical_client_coordinates,character_mean_score
    global RapidOCR,ImageGrab,np,INPUT
    if Path.cwd().resolve()!=ROOT.resolve():
        raise RuntimeError('requires the installed runtime directory')
    sys.path.insert(0,str(ROOT))
    os.environ['WOWS_GAME_ROOT']=str(GAME)
    from tools.auto_task_daemon import user,process_path,game_window
    from wows_autopilot.windows_input import configure_thread_dpi_api,physical_client_coordinates,INPUT
    from wows_autopilot.vision import character_mean_score
    from rapidocr_onnxruntime import RapidOCR
    from PIL import ImageGrab
    import numpy as np
    configure_thread_dpi_api(user)
    user.GetClientRect.argtypes=[W.HWND,C.POINTER(W.RECT)]
    user.ClientToScreen.argtypes=[W.HWND,C.POINTER(W.POINT)]


def launcher():
    if game_window():raise RuntimeError('game already open')
    hwnd=user.GetForegroundWindow()
    pid=W.DWORD()
    user.GetWindowThreadProcessId(hwnd,C.byref(pid))
    if PureWindowsPath(process_path(pid.value) or '')!=PureWindowsPath('C:/ProgramData/Wargaming.net/GameCenter/wgc.exe'):
        raise RuntimeError('WGC not in foreground')
    if user.GetAsyncKeyState(0x7b)&0x8000 or user.GetAsyncKeyState(0x1b)&0x8000:raise RuntimeError('stop')
    box,pt=W.RECT(),W.POINT(0,0)
    if not user.GetClientRect(hwnd,C.byref(box)) or not user.ClientToScreen(hwnd,C.byref(pt)):raise RuntimeError('geometry')
    return hwnd,pid.value,pt.x,pt.y,box.right,box.bottom
def inspect(engine):
    binding=launcher()
    _,_,x,y,w,h=binding
    if not (640<=w<=2560 and 440<=h<=1440):raise RuntimeError('unexpected WGC size')
    im=ImageGrab.grab(bbox=(x,y,x+w,y+h),all_screens=True)
    if binding!=launcher():raise RuntimeError('focus changed')
    data,_=engine(np.asarray(im.convert('RGB'))[:,:,::-1].copy())
    labels=[]
    for quad,raw,score in data or []:
        t=''.join(raw.split()).lower()
        if any(k in t for k in ('warships','worldof','战舰','游戏','开始','启动','运行','更新','登录','连接','play','asia','亚洲','安装','启动器','游戏中心','服务器')):
            labels.append((t[:30],round(character_mean_score(raw,score),4),round(sum(p[0] for p in quad)/4),round(sum(p[1] for p in quad)/4)))
    return binding,labels


def start_point(labels,w,h):
    if not any(t=='warships' and score>=.9 and x<w*.32 and y<h*.4 for t,score,x,y in labels):
        return None
    if not any(t=='asia' and score>=.85 for t,score,x,y in labels):
        return None
    if not any('正在运行最新的游戏版本' in t and score>=.9 for t,score,x,y in labels):
        return None
    buttons=[(x,y) for t,score,x,y in labels if t in ('开始','开始游戏','play') and score>=.75 and .04*w<x<.20*w and .36*h<y<.5*h]
    return buttons[0] if len(buttons)==1 else None


def idle():
    if Path.cwd().resolve()!=ROOT.resolve():raise RuntimeError('requires the installed runtime directory')
    status=json.loads((ROOT/'output/auto-task-status.json').read_bytes())
    if (status.get('task') or status.get('run_pid') or (ROOT/'output/auto-task-stop.json').exists()
            or user.GetAsyncKeyState(0x7b)&0x8000 or user.GetAsyncKeyState(0x1b)&0x8000):
        raise RuntimeError('busy or stopped')


def running():
    from wows_autopilot.windows_session import local_game_running
    listing = subprocess.check_output(['tasklist', '/fo', 'csv', '/nh'],
                                      creationflags=subprocess.CREATE_NO_WINDOW)
    return local_game_running(listing.decode('mbcs', errors='replace'))


def run():
    idle()
    if running():
        print('already running')
        return
    # Same entry point as the installed ASIA desktop shortcut.
    subprocess.Popen([str(GAME/'wgc_api.exe'),'--open'],cwd=GAME)
    engine=RapidOCR(use_angle_cls=False)
    deadline=time.monotonic()+60
    prior=None
    while time.monotonic()<deadline:
        idle()
        if running():return
        try:
            b,labels=inspect(engine)
        except RuntimeError as exc:
            if str(exc) not in ('WGC not in foreground','unexpected WGC size','focus changed'):raise
            prior=None
            time.sleep(.5)
            continue
        p=start_point(labels,*b[-2:])
        if p and prior==(b,p):break
        prior=(b,p)
        time.sleep(.5)
    else:raise TimeoutError('no stable matching Play button')
    if launcher()!=b:raise RuntimeError('lost WGC')
    x,y=b[2]+p[0],b[3]+p[1]
    user.WindowFromPoint.argtypes=[W.POINT]
    user.WindowFromPoint.restype=W.HWND
    user.GetAncestor.argtypes=[W.HWND,W.UINT]
    user.GetAncestor.restype=W.HWND
    def check():
        idle()
        if running():raise RuntimeError('game already running')
        if (launcher()!=b or user.GetAncestor(user.WindowFromPoint(W.POINT(x,y)),2)!=b[0] or
            Path('output/auto-task-stop.json').exists() or json.loads(Path('output/auto-task-status.json').read_bytes()).get('task')):
            raise RuntimeError('launch cancelled')
    check()
    if not user.SetCursorPos(x,y):raise RuntimeError('cursor')
    time.sleep(.10)
    pt=W.POINT()
    if not user.GetCursorPos(C.byref(pt)) or (pt.x,pt.y)!=(x,y):raise RuntimeError('pointer moved')
    check()
    user.SendInput.argtypes=[W.UINT,C.POINTER(INPUT),C.c_int]
    user.SendInput.restype=W.UINT
    pair=(INPUT*2)()
    pair[0].mi.dwFlags=2
    pair[1].mi.dwFlags=4
    n=user.SendInput(2,pair,C.sizeof(INPUT))
    if n==1:user.SendInput(1,C.byref(pair[1]),C.sizeof(INPUT))
    print('World of Warships ASIA Play click',n)
    if n!=2:raise RuntimeError('incomplete click')
    for i in range(100):
        if game_window():
            print('game window',game_window())
            return
        time.sleep(1)
    raise TimeoutError('game window not observed')


def ensure_port():
    from tools.queue_asymmetric_port import return_only
    runtime=ROOT/'.venv-runtime/Scripts/python.exe'
    deadline=time.monotonic()+150
    while time.monotonic()<deadline:
        idle()
        status=json.loads((ROOT/'output/auto-task-status.json').read_bytes())
        try:
            mod=json.loads((PROBE.parent/'AutoTask/auto-task.json').read_bytes())
            probe=json.loads((PROBE/'paused-status.json').read_bytes())
        except (ValueError,OSError):
            time.sleep(.5)
            continue
        if 0<=time.time()-mod.get('at',0)<=10:
            if mod.get('in_battle') is True:raise RuntimeError('active battle')
            window=game_window()
            if (mod.get('in_battle') is False and window and window[0]==user.GetForegroundWindow()
                    and probe.get('state')=='paused' and (PROBE/'pause.json').exists()):
                subprocess.run([str(runtime),'tools/bind_foreground_game.py'],check=True,creationflags=subprocess.CREATE_NO_WINDOW)
                subprocess.run([str(runtime),'tools/vm_runtime.py','verify','--client'],check=True,creationflags=subprocess.CREATE_NO_WINDOW)
                return_only(PROBE,timeout=90)
                return
        time.sleep(.5)
    raise TimeoutError('idle, foreground client not verified')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ensure-port',action='store_true',required=True)
    parser.parse_args()
    configure_guest()
    with physical_client_coordinates(user):
        run()
        ensure_port()

