"""One isolated preparation worker per duty. Retain computed slices only until stop."""
from __future__ import annotations

from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
import json
import shutil
import tempfile
from time import perf_counter
import numpy as np
import zstandard

from tools import build_aim_policies as compiler
from wows_autopilot import aim_policies, fixed_aim, fixed_ammo, fleet_motion, plate_views
from wows_autopilot.duty_plan import COOP,allowed_ship
from wows_autopilot.fleet_weapons import ROOT, BUILD
from wows_autopilot.surface_ship_facts import coarse_ship_spec

from .armor import export_for_match, prepare
from .catalogue import digest, encoded, shape
from .roster import Match


@lru_cache(maxsize=1)
def _grids():
    """Regenerate the release grid from own batteries, no downloaded enemy policies."""
    rows={}
    for s in compiler.profiles():
        rows.setdefault(aim_policies.signature(s),set()).add(s.range_km)
    return {signature:sorted(reaches) for signature,reaches in rows.items()}


def grid_profile(shell):
    # The released reader matches the nearest 0.1-km HUD bin. Keep the
    # unrounded measured range separately as the physical limit.
    candidates=_grids().get(aim_policies.signature(shell),())
    closest=min(candidates,key=lambda r:abs(r-shell.range_km),default=None)
    if closest is None or abs(closest-shell.range_km)>.05001:
        return shell
    return replace(shell,range_km=closest)


def profile_id(shells):
    return tuple((aim_policies.signature(s), s.range_km, s.ship, s.ammo) for s in shells)


def shape_id(row,dim):
    # Keep the same nested shape and serialization as build_aim_policies.
    value=[sorted(shape(row)),[dim.length,dim.deck_height,dim.waterline_height]]
    return digest(json.dumps(value).encode('ascii'))


def compile_contact(root,keys,dim,setup):
    scores=compiler.measure(dim,sorted(keys),setup,root=root)
    if scores is None or not np.isfinite(scores).all() or scores.min()<0 or scores.max()>1.00000001:
        raise ValueError('invalid contact integral')
    return scores


@dataclass(frozen=True)
class Entry:
    batch: int
    owner: int
    rounds: tuple
    dimensions: dict
    root: Path
    stats: dict


def clear_worker():
    # Only this isolated worker uses these readers. No live service is imported.
    for module in (aim_policies,fixed_aim,fixed_ammo,plate_views,fleet_motion):
        for fn in vars(module).values():
            if getattr(fn,'__module__',None)==module.__name__ and hasattr(fn,'cache_clear'):
                fn.cache_clear()


class Task:
    """One explicit context per plan. No player state or actuator handle is accepted."""
    def __init__(self,catalogue,client,work,*,revision):
        self.revision=revision
        self.catalogue=catalogue
        self.client=client
        self.work=Path(work)
        self.blocks={}
        self.recipes={}
        self.current=None
        self.session=None
        self.slice=None
        self.last=None
        self.closed=True
        self.reason='not started'
        self.receipts=[]

    def __enter__(self):
        if self.reason!='not started':
            raise RuntimeError('a duty cannot be resumed after termination')
        self.stamp=self.revision['stamp']
        self.source=self.revision['source']
        if (self.revision['build']!=self.client.build or
                self.catalogue.revision(self.stamp)!=(self.client.build,self.source) or
                self.client.stamp(self.client.parameter_file())!=self.stamp):
            raise ValueError('refresh changed resources before planning')
        self.calibration=fleet_motion.catalogue(ROOT)['source_sha256']
        if self.client.build==BUILD and self.source!=self.calibration:
            raise ValueError('own fire calibration does not match installation')
        self.work.mkdir(parents=True,exist_ok=True)
        self._tmp=tempfile.TemporaryDirectory(prefix='duty-',dir=self.work)
        self.path=Path(self._tmp.name)
        self.closed=False
        self.reason='active'
        return self

    def check(self):
        if self.closed:
            raise RuntimeError('duty is closed')
        if self.catalogue.revision(self.stamp)!=(self.client.build,self.source):
            raise RuntimeError('contact revision changed during duty')

    def _plan(self,rounds):
        rounds=tuple(map(grid_profile,rounds))
        key=profile_id(rounds)
        if key not in self.recipes:
            offsets,basic=compiler.plan(rounds)
            _,wide=compiler.plan(rounds,wide=True)
            count=offsets[sum(s.kind=='HE' for s in rounds)]
            sections={}
            for start,shell in zip(offsets,rounds):
                signature=aim_policies.signature(shell)
                # A nonstandard fit used exact plate integration before the
                # package split. Do not invent a neighbouring discrete grid.
                if shell.range_km not in _grids().get(signature,()):
                    continue
                sections.setdefault(signature,[]).append(
                    dict(max_km=shell.range_km,start=start if shell.kind=='HE' else start-count,
                         km=compiler.distances(shell)))
            self.recipes[key]=basic,wide,sections,count,offsets[-1]-count
        return self.recipes[key]

    def warm(self,match,rounds,*,cancelled=lambda:False):
        """Only roster-derived ships may be warmed. Do not pass motion or hidden positions."""
        self.check()
        started=perf_counter()
        if not isinstance(match,Match) or match.build!=self.client.build or not allowed_ship(match.own,match.mode):
            raise ValueError('unsupported match or duty hull')
        if self.session is not None and self.session!=match.session:
            self.last=None  # new session has its own battle serial domain
        if not rounds or any(s.ship!=match.own for s in rounds):
            raise ValueError('owner mismatch')
        if len(rounds)==2:
            if not (rounds[0].kind==rounds[1].kind=='CS' and not rounds[0].alternate and
                    rounds[1].alternate and rounds[0].range_km==rounds[1].range_km and
                    rounds[0].physics==rounds[1].physics):
                raise ValueError('incomplete alternate pair')
        elif len(rounds)!=1 or rounds[0].kind!='HE':
            raise ValueError('only HE or a complete SAP pair')
        key=profile_id(map(grid_profile,rounds))
        if self.last and (match.serial<self.last[0].serial or
                          (match.serial==self.last[0].serial and match!=self.last[0])):
            raise ValueError('stale or changed roster for the bound match')
        self.end_match()
        self.slice=tempfile.TemporaryDirectory(prefix='match-',dir=self.path)
        try:
            entry=self._prepare(match,rounds,key,cancelled,started)
            self.check()
            if cancelled():
                raise InterruptedError('aborted before activation')
        except BaseException:
            self.close('interrupted')
            raise
        self.session=match.session
        self.last=match,key
        self.current=entry
        self.receipts.append(entry.stats)
        return entry

    def _prepare(self,match,rounds,key,cancelled,started):
        if cancelled():raise InterruptedError('cancelled at roster')
        records=self.catalogue.rows(self.stamp,sorted(set(match.enemies)))
        # Membership in the actual ordinary match is required in addition to
        # the data filters. This never adds a vessel to either own duty list.
        eligible={pid:r for pid,r in records.items()
                  if r['status'] in ('candidate','requires_roster') and
                  (r['group']!='coopOnly' or match.mode==COOP)}
        rows={pid:r for pid,r in eligible.items() if r.get('recipes')}
        models={pid:coarse_ship_spec(r['fact'])['dimensions'] for pid,r in eligible.items()}
        stat=prepare(self.catalogue,self.client,rows,cancelled=cancelled)
        batch=len(self.receipts)+1
        local=Path(self.slice.name)
        folder=local/'assets/fleet'
        folder.mkdir(parents=True)
        for name in ('motion.json','fixed-ammo.json','weapons.json'):
            shutil.copyfile(ROOT/'assets/fleet'/name,folder/name)
        export_for_match(self.catalogue,rows,self.source,match.build,folder,
                         calibration=self.calibration,schema_build=BUILD)
        plates_end=perf_counter()
        plan,guard,bindings,he,sap=self._plan(rounds)
        summary=dict(schema=5,build=BUILD,client_build=match.build,source_sha256=self.source,angles=plate_views.BEARINGS,
                     points=fixed_aim.POINTS,states=['fresh','structure_reduced'],
                     he_count=he,sap_count=sap,targets={},batteries=bindings,hulls={},
                     plate_sha256=digest((folder/'plate-views.json').read_bytes()),
                     round_sha256=digest((folder/'fixed-ammo.json').read_bytes()))
        dst=folder/'aim-policies'
        dst.mkdir()
        cold=warm=0
        for pid,row in sorted(rows.items()):
            if cancelled():raise InterruptedError('stopped during preheat')
            dim=models[pid]
            identity=shape_id(row,dim)
            summary['targets'][str(pid)]=identity
            if identity in summary['hulls']:continue
            cache_key=(self.stamp,identity,key)
            blob=self.blocks.get(cache_key)
            if blob is None:
                scores=compile_contact(local,shape(row),dim,plan)
                wide=compile_contact(local,shape(row),dim,guard)
                raw=b''.join(compiler.encode(a,he,b) for a,b in zip(scores,wide))
                blob=zstandard.ZstdCompressor(level=3).compress(raw)
                self.blocks[cache_key]=blob
                cold+=1
            else:
                warm+=1
            with (dst/(identity[0]+'.bin')).open('ab') as sink:
                summary['hulls'][identity]=dict(dimensions=[dim.length,dim.deck_height,dim.waterline_height],
                    offset=sink.tell(),size=len(blob),sha256=digest(blob))
                sink.write(blob)
        (folder/'aim-policies.json').write_bytes(encoded(summary))
        for pid in rows:
            if not aim_policies.warm(local,models[pid]):
                raise ValueError('unverified policy slice')
        stats=dict(batch=batch,build=match.build,owner=match.own,mode=match.mode,
                   roster=len(match.enemies),distinct=len(set(match.enemies)),eligible=len(eligible),
                   excluded_or_unknown=len(set(match.enemies))-len(eligible),detailed=len(rows),
                   coarse_only=len(eligible)-len(rows),ammo=[s.ammo for s in rounds],
                   reach=round(rounds[0].range_km,5),plates=stat,
                   built=cold,reused=warm,task_blocks=len(self.blocks),
                   task_policy_bytes=sum(map(len,self.blocks.values())),
                   preparation_seconds=round(plates_end-started,5),
                   total_seconds=round(perf_counter()-started,5))
        return Entry(batch,match.own,tuple(rounds),models,local,stats)

    def end_match(self):
        self.current=None
        if self.slice is not None:
            self.slice.cleanup()
            self.slice=None
        # Drop decoded plates and paths. Keep fitted plans and compact blocks.
        clear_worker()

    def close(self,reason='cancelled'):
        if self.closed:return
        self.closed=True
        self.reason=reason
        self.current=self.last=self.session=None
        self.blocks.clear()
        self.recipes.clear()
        self.end_match()
        _grids.cache_clear()
        self._tmp.cleanup()

    def __exit__(self,kind,exc,tb):
        self.close('completed' if kind is None else 'interrupted')


def prime():
    """Compile the worker's numerical kernel before any roster arrives."""
    from numba import typeof
    _grids()
    shell=compiler.profiles()[0]
    setup=compiler.plan([shell])[1]
    # Only types, no artificial ships or samples feed the duty model.
    vector=np.frombuffer(b'\x00',dtype='u1')
    args=(np.empty((1,4),np.int64),np.empty(1,np.int64),vector,vector,
          np.empty(1),vector,np.empty((1,1,2,1)),*setup)
    if hasattr(compiler.integrate,'compile'):
        compiler.integrate.compile(tuple(map(typeof,args)))
