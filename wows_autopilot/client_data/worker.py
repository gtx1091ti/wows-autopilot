"""Unprivileged, read-only contact preparation. The parent owns the duty lifetime."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import threading
from time import monotonic

from .profile import ROOT, atomic, checksum, local_path, read_profile

VARIABLE = 'WOWS_CONTACT_SCOPE'


def _folder(root, token):
    if not isinstance(token,str) or not re.fullmatch('duty-[0-9a-f]{32}',token):
        raise ValueError('invalid preparation task')
    return local_path(root,'work',token)


def _read(path):
    return json.loads(path.read_bytes())


class DutyWorker:
    """One pipe per independent duty. Only the worker holds fitted policies."""
    def __init__(self,root=ROOT):
        self.root=Path(root)
        read_profile(root,required=True)
        self.token='duty-'+secrets.token_hex(16)
        self.folder=_folder(root,self.token)
        self.folder.mkdir(parents=True)
        try:
            child=dict(os.environ,NUMBA_CACHE_DIR=str(local_path(root,'kernels')),
                       OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1',OMP_NUM_THREADS='1')
            child.pop(VARIABLE,None)
            self.process=subprocess.Popen(
                [sys.executable,'-B','-m','wows_autopilot.client_data.worker',self.token],
                cwd=root,env=child,stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        except BaseException:
            shutil.rmtree(self.folder)
            raise
        self.stopped=False

    def close(self):
        if self.stopped:
            return
        self.stopped=True
        self.process.stdin.close()  # EOF also cancels on parent death
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            self.process.wait(timeout=5)
        if self.folder.is_dir() and self.folder.resolve()==_folder(self.root,self.token):
            shutil.rmtree(self.folder)


def _status(path):
    data=_read(path)
    if data.get('error'):
        raise ValueError('本地舰船资料准备失败，'+data['error'])
    return data


def wait_ready(root, token, timeout=45):
    """Called by the port process before requesting a queue, never from a shot."""
    folder=_folder(root,token)
    until=monotonic()+timeout
    import time
    while folder.is_dir() and monotonic()<until:
        if (folder/'failure.json').is_file():
            _status(folder/'failure.json')
        if (folder/'started.json').is_file():
            return _status(folder/'started.json')
        time.sleep(.03)
    raise TimeoutError('舰船资料准备进程未就绪，未申请出航')


class Ticket:
    """Publish one immutable directory only after all payloads have passed validation."""
    def __init__(self, root, plan, token):
        folder=_folder(root,token)
        if not (folder/'started.json').is_file():
            raise ValueError('contact worker not running')
        _status(folder/'started.json')
        self.installation=Path(root)
        self.folder=folder
        self.error=None
        self.root=None
        self.targets=frozenset()
        self.ready=threading.Event()
        self.closed=threading.Event()
        nonce=secrets.token_hex(16)
        self.request=dict(nonce=nonce,capture=plan['capture_id'],
                          identity=plan['battle_identity'],binding=plan['battle_binding'],
                          range_km=plan['initial_weapon_range_observation']['main_range_km'],
                          armament=plan['motion_loadout']['armament'])
        atomic(folder/(nonce+'.request'),self.request)
        threading.Thread(target=self._watch,daemon=True,name='contact-readiness').start()

    def _watch(self):
        try:
            deadline=monotonic()+90
            path=self.folder/(self.request['nonce']+'.ready')
            while not self.closed.is_set() and monotonic()<deadline and self.folder.is_dir():
                if path.is_file():
                    data=_read(path)
                    if data.get('nonce')==self.request['nonce']:
                        if data.get('error'):
                            raise ValueError(data['error'])
                        match=self.folder/data['folder']
                        if (not match.is_relative_to(self.folder) or match.resolve()!=match or
                                len(match.relative_to(self.folder).parts)!=2 or
                                not match.parent.name.startswith('duty-') or not match.name.startswith('match-')):
                            raise ValueError('unverified contact directory')
                        from wows_autopilot import aim_policies,plate_views
                        if checksum(match/'assets/fleet/aim-policies.json')!=data['sha256']:
                            raise ValueError('changed preheat manifest')
                        policy=aim_policies.manifest(match)
                        plates=plate_views.manifest(match)
                        revision=read_profile(self.installation,required=True)
                        if (policy['client_build']!=revision['build'] or
                                policy['source_sha256']!=revision['source'] or
                                plates['client_source_sha256']!=revision['source'] or
                                plates['client_build']!=revision['build'] or
                                set(plates['ships'])!=set(policy['targets'])):
                            raise ValueError('changed contact revision')
                        for key in policy['hulls']:
                            aim_policies._read(match,key)
                        if plates['ships']:
                            plate_views._panels(match)
                        self.stats=data['stats']
                        self.targets=frozenset(map(int,policy['targets']))
                        self.root=match
                        print(json.dumps({'contact_ready':self.stats}),flush=True)
                        return
                if (self.folder/'failure.json').exists():
                    _status(self.folder/'failure.json')
                self.closed.wait(.01)
            if self.closed.is_set():return
            raise TimeoutError('no local contact receipt')
        except Exception as exc:
            self.error=str(exc)
            print('contact preparation:',repr(exc),file=sys.stderr,flush=True)
        finally:
            self.ready.set()

    def get(self):
        if self.closed.is_set():
            raise ValueError('expired contact data')
        if not self.ready.is_set():
            return None
        if self.error:
            raise ValueError('舰船瞄点资料校验失败，'+self.error)
        return self.root

    def close(self):
        self.closed.set()
        self.ready.wait(.25)
        if self.folder.is_dir():
            (self.folder/(self.request['nonce']+'.finished')).touch()


def _request(job,folder,request,cancel):
    from .roster import fitted_rounds
    capture=request['capture']
    if not re.fullmatch(r'asymmetric-battle-[0-9]{8}T[0-9]{12}Z',capture):
        raise ValueError('invalid preparation capture')
    path=ROOT/'evidence/telemetry/trials'/capture
    if path.resolve()!=path:
        raise ValueError('linked preparation capture')
    plan=_read(path/'asymmetric-bound-plan.json')
    frame=_read(path/'asymmetric-bind-frame.json')
    if (capture!=plan['capture_id'] or request['identity']!=plan['battle_identity'] or
            request['binding']!=plan['battle_binding'] or
            request['armament']!=plan['motion_loadout']['armament'] or
            request['range_km']!=plan['initial_weapon_range_observation']['main_range_km']):
        raise ValueError('different plan at contact handoff')
    match,rounds=fitted_rounds(frame,plan)
    entry=job.warm(match,rounds,cancelled=cancel)
    return dict(nonce=request['nonce'],folder=entry.root.relative_to(folder).as_posix(),
                stats=entry.stats,sha256=checksum(entry.root/'assets/fleet/aim-policies.json'))


def serve(token):
    folder=_folder(ROOT,token)
    started=folder/'started.json'
    # A blocking CRT read on a background thread can hold the descriptor
    # table while Windows imports NumPy. Check pipe ownership without a read.
    if os.name=='nt':
        import ctypes,msvcrt
        pipe=ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdin.fileno()))
        peek=ctypes.windll.kernel32.PeekNamedPipe
        def stopped():
            return not peek(pipe,None,0,None,None,None)
    else:
        from select import select
        def stopped():
            return bool(select([sys.stdin],[],[],0)[0])
    from time import sleep
    start=monotonic()
    try:
        from .catalogue import Catalogue,InstalledBuild
        from .task import Task,prime
        from wows_autopilot.runtime_paths import game_root
        revision=read_profile(ROOT,required=True)
        client=InstalledBuild(game_root(),revision['build'])
        store=Catalogue(local_path(ROOT,'registry.sqlite'))
        with Task(store,client,folder,revision=revision) as job:
            prime()
            atomic(started,dict(seconds=round(monotonic()-start,4)))
            last=None
            while not stopped():
                sleep(.02)
                if last and (folder/(last+'.finished')).exists():
                    job.end_match()
                    (folder/(last+'.finished')).unlink(missing_ok=True)
                    (folder/(last+'.ready')).unlink(missing_ok=True)
                    last=None
                # Each hand-off has its own immutable filenames. On Windows
                # replacing a receipt while a second reader opens it can fail.
                pending=next(folder.glob('*.request'),None)
                if pending is None:
                    continue
                request=_read(pending)
                pending.unlink()
                if (not re.fullmatch('[0-9a-f]{32}',request['nonce']) or
                        pending.stem!=request['nonce']):
                    raise ValueError('invalid preheat request')
                last=request['nonce']
                if (folder/(last+'.finished')).exists():
                    continue
                receipt=_request(job,folder,request,stopped)
                if not stopped():
                    atomic(folder/(last+'.ready'),receipt)
    except Exception as error:
        if not stopped():
            failure={'error':str(error) or type(error).__name__}
            atomic(started if not started.exists() else folder/'failure.json',failure)
            raise


if __name__=='__main__':
    serve(sys.argv[1])
