"""Offline client inspection. Publish one verified revision, never an unofficial duty role."""
from __future__ import annotations

from contextlib import contextmanager,closing
from pathlib import Path
import json
import os
import shutil
import time
import uuid

from .profile import (ROOT, FORMAT, MARKER, ACTIVE, SCHEMA_BUILD, atomic, checksum,
                      local_path, read_profile, verify_files)

CONFIRM='WOWS_CONFIRMED_MIGRATION'
REPORT='output/client-migration.json'


def latest(game):
    folder=Path(game)/'bin'
    if not folder.is_dir():
        return None
    builds=[p.name for p in folder.iterdir() if p.name.isascii() and p.name.isdigit()
            and 6<=len(p.name)<=10 and p.name[0]!='0'
            and (p/'bin64/WorldOfWarships64.exe').is_file()]
    return max(builds,key=int,default=None)


def requested(game,root=ROOT):
    """Only the exact revision on the launcher prompt may be newly activated."""
    candidate=latest(game)
    if not candidate or int(candidate)<int(SCHEMA_BUILD):
        raise ValueError('无法识别客户端或客户端早于已校准版本')
    confirmed=os.environ.get(CONFIRM)
    if confirmed and confirmed!=candidate:
        raise ValueError('确认后客户端版本发生变化，请重新执行迁移')
    if candidate!=SCHEMA_BUILD and not confirmed:
        old=read_profile(root)
        if not old or old['build']!=candidate:
            raise ValueError('请在启动器确认本次客户端迁移')
    return candidate


def _inventory(client,root):
    from .catalogue import digest,encoded
    from .compatibility import check_controls
    if latest(client.game)!=client.build:
        raise ValueError('客户端在检查过程中更新了')
    exe=client.directory/'bin64/WorldOfWarships64.exe'
    if exe.resolve()!=exe or exe.stat().st_size<1:
        raise ValueError('无效的游戏客户端路径')
    indexes={}
    for pattern in ('gui.idx','system_data.idx','spaces_*.idx','vehicles*.idx'):
        for entry in sorted(client.index.glob(pattern)):
            if entry.resolve()!=entry or entry.stat().st_size>128*1024*1024:
                raise ValueError('客户端索引路径或大小异常')
            indexes[entry.name]=checksum(entry)
    packaged={}
    # Modified or truncated packages must invalidate an otherwise unchanged index.
    for item in (client.game/'res_packages').glob('*.pkg'):
        if item.name.lower().startswith(('gui','system_data','spaces_','vehicles')):
            info=item.stat()
            packaged[item.name]=(info.st_size,info.st_mtime_ns)
    return digest(encoded([client.build,checksum(exe),indexes,packaged,check_controls(client,root),
                           checksum(root/MARKER),checksum(root/'assets/fleet/client-reference.json')]))


def _outputs(directory):
    result={}
    for f in sorted(directory.rglob('*')):
        if f.resolve()!=f:
            raise ValueError('unexpected linked client data')
        if f.is_file():
            if f.suffix not in {'.json','.png','.npz','.unbound','.settings'}:
                raise ValueError('unexpected client output '+f.name)
            result[f.relative_to(directory).as_posix()]=checksum(f)
    return result


def _summary(rows,known):
    from collections import Counter
    return dict(ships=len(rows),groups=dict(Counter(r['status'] for r in rows.values())),
        added=sorted(rows.keys()-known.keys()),removed=sorted(known.keys()-rows.keys()),
        reclassified=sorted(i for i in rows.keys() & known.keys() if known[i]['group']!=rows[i]['group']),
        changed=sorted(i for i in rows.keys() & known.keys() if known[i]!=rows[i]))


def prepare(game,build,root=ROOT,*,progress=lambda s:None):
    """Validate without publishing. The old profile and DB revision remain selectable."""
    from . import armor,compatibility,enemy,navigation
    from .catalogue import Catalogue,InstalledBuild,digest,encoded
    from .task import prime
    from ..ship_identity import PORT_SHIPS
    start=time.monotonic()
    root=Path(root).resolve()
    client=InstalledBuild(game,build)
    recipe=json.loads((root/MARKER).read_bytes())
    if recipe['format']!=FORMAT or recipe['build']!=SCHEMA_BUILD or int(build)<int(SCHEMA_BUILD):
        raise ValueError('unsupported local preparation format')
    prior=read_profile(root)
    progress('正在核对客户端版本、资源索引和按键界面')
    inventory=_inventory(client,root)
    store=Catalogue(local_path(root,'registry.sqlite'))
    before=store.current()
    previous_rows=store.rows(before[0]) if before else {}
    progress('正在检查舰船、弹药、技能和配件')
    parsed={}
    def validate(params,source):
        index,modes=compatibility.check_parameters(params,source,client,root)
        parsed.update(index=index,modes=modes,params=params)
    rev=store.refresh(client,validate=validate,publish=False)
    rows=store.rows(rev['stamp'])
    if len(rows)!=rev['total']:
        raise ValueError('incomplete local inventory')
    if any(row['status']=='unsupported' or row.get('geometry_missing') for row in rows.values()):
        raise ValueError('存在无法核验的合法舰船或缺少船体模型，请检查游戏文件')
    stamp=rev['stamp']
    identity=dict(format=FORMAT,schema_build=SCHEMA_BUILD,build=build,source=rev['source'],stamp=stamp,
                  inventory=inventory,recipe=checksum(root/MARKER))
    changes=_summary(rows,previous_rows)
    progress('正在比对模式、地图和海岸数据')
    parent=local_path(root,'revisions')
    parent.mkdir(parents=True,exist_ok=True)
    # A plain folder. Those of tempfile are private, and renamed into place by an elevated
    # update they stayed closed to the service at its next ordinary start.
    out=parent/('.inspection-'+uuid.uuid4().hex)
    out.mkdir()
    try:
        previous=None
        if prior and prior['build']!=SCHEMA_BUILD:
            verify_files(root)
            previous=(local_path(root,'revisions',prior['revision']),prior['build'])
        if build==SCHEMA_BUILD:
            # The installed data must match even for a new installation of
            # the original release. Do not enrol a same-number client patch.
            maps=navigation.assemble(client,rev['source'],parsed['modes'],root=root)
            fleet=dict(verified_own=len(PORT_SHIPS),source='bundled')
        else:
            maps=navigation.assemble(client,rev['source'],parsed['modes'],out,root=root,previous=previous)
            progress('正在匹配舰船运动、射界、弹道和碰撞模型')
            fleet=enemy.export(client,parsed['params'],rev['source'],parsed['index'],rows,out,root=root)
        del parsed['params']
        progress('正在核验船体装甲，首次建立资料需要几分钟')
        plates=armor.prepare(store,client,rows)
        prime()
        if _inventory(client,root)!=inventory or client.stamp(client.parameter_file())!=stamp:
            raise ValueError('检查时客户端资源发生变化，请重新迁移')
        files=_outputs(out)
        identity['revision']=digest(encoded([identity,files]))
        proof=out/'verified.json'
        atomic(proof,dict(identity=identity,files=files))
        record=dict(identity,proof=checksum(proof))
        destination=local_path(root,'revisions',identity['revision'])
        if destination.exists():
            if checksum(destination/'verified.json')!=record['proof'] or any(
                    checksum(destination/n)!=expected for n,expected in files.items()):
                raise ValueError('现有本地版本资料已损坏，未切换版本')
        else:
            out.rename(destination)
    finally:
        shutil.rmtree(out,ignore_errors=True)
    return record,dict(build=build,previous_build=(prior or {}).get('build'),maps=maps,fleet=fleet,
                       catalog=changes,armor=plates,seconds=round(time.monotonic()-start,3))


@contextmanager
def activate(game,root=ROOT,*,progress=lambda s:None):
    """Commit after the launcher's normal registration/verification also succeeds."""
    from .catalogue import Catalogue
    from .profile import active
    root=Path(root).resolve()
    build=requested(game,root)
    previous=read_profile(root)
    store=Catalogue(local_path(root,'registry.sqlite'))
    prior=store.current()
    stage='prepare'
    def report(message):
        nonlocal stage
        stage=message
        progress(message)
    try:
        record,summary=prepare(game,build,root,progress=report)
        report('正在校验新版本并切换港口组件')
        try:
            store.bind(record['stamp'])
            atomic(root/ACTIVE,record)
            active.cache_clear()
            verify_files(root)
            if latest(game)!=build:
                raise ValueError('游戏在切换前发生更新')
            yield summary
            atomic(root/REPORT,dict(ok=True,**summary))
        except BaseException:
            if previous:
                atomic(root/ACTIVE,previous)
            else:
                (root/ACTIVE).unlink(missing_ok=True)
            store.bind(prior[0] if prior else None)
            active.cache_clear()
            raise
    except BaseException as exc:
        atomic(root/REPORT,dict(ok=False,build=build,stage=stage,error=str(exc)[:700],
                                previous_build=(previous or {}).get('build')))
        raise



def copy_cache(old,new):
    """Only clone our versioned, content-addressed data, never code or a queue command."""
    source=local_path(old,'registry.sqlite')
    if not source.is_file() or not (Path(new)/MARKER).is_file():
        return
    import sqlite3
    dest=local_path(new,'registry.sqlite')
    dest.parent.mkdir(parents=True,exist_ok=True)
    if dest.exists():
        raise ValueError('the new package already contains client data')
    with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as src, \
            closing(sqlite3.connect(dest)) as db:
        if src.execute('PRAGMA quick_check').fetchone()!=('ok',):
            raise ValueError('本地舰船缓存损坏，需重新检查')
        src.backup(db)


def previous_client(game,build):
    folders=Path(game)/'bin'
    return max((d.name for d in folders.iterdir() if d.name.isascii() and d.name.isdigit()
        and 6<=len(d.name)<=10 and int(d.name)<int(build) and
        (d/'res_mods/PnFMods/AutoTask/control-mode.json').is_file()),key=int,default=None)


def migration_settings(game,build,old,preference=None):
    """Return a config and mode. Never transfer a running order, credentials or another mod."""
    if not old or old==build:
        return preference,None
    game=Path(game).resolve()
    def folder(version):
        if not version.isascii() or not version.isdigit() or not 6<=len(version)<=10:
            raise ValueError('invalid preferences version')
        path=game/'bin'/version/'res_mods/PnFMods/AutoTask'
        if path.resolve()!=path:
            raise ValueError('linked client settings')
        return path
    src,dst=folder(old),folder(build)
    if (dst/'control-mode.json').exists():
        return preference,None
    def read(name):
        path=src/name
        if not path.exists():
            return None
        if path.resolve()!=path or path.stat().st_size>65536:
            raise ValueError('unexpected control file')
        row=json.loads(path.read_bytes())
        if not isinstance(row,dict) or row.get('schema')!=1:
            raise ValueError('invalid previous control file')
        return row
    control=read('control-mode.json')
    mode=preference or (control or {}).get('mode')
    if mode not in (None,'internal','external'):
        raise ValueError('unrecognized control mode')
    target=dst/'external-task.json'
    settings=read(target.name)
    if not settings or target.exists():
        return mode,None
    from ..duty_plan import freeze_plan
    if settings.get('daily_plan')!=[]:
        freeze_plan(settings)
    keys=('schema','ship_choice','count','daily_plan','guard','collect_containers',
          'container_type','login_start','exit_when_done','research','research_after','pace','restart')
    clean={k:settings[k] for k in keys if k in settings}
    if any(type(clean.get(k)) is not bool for k in ('guard','login_start','exit_when_done')):
        raise ValueError('invalid previous task settings')
    return mode,(target,dict(clean,action='save',session=None,battle_seq=0,at=0))


def migration_record(game,build,old):
    """Finished rounds of the research plan. Without them its consent to a reset is void."""
    if not old or old==build or not all(v.isascii() and v.isdigit() and 6<=len(v)<=10 for v in (old,build)):
        return None
    src,dst=(Path(game).resolve()/'bin'/v/'res_mods/PnFMods/AutoTask/research-record.json' for v in (old,build))
    if dst.exists() or not src.is_file() or src.resolve()!=src or src.stat().st_size>4096:
        return None
    try:
        row=json.loads(src.read_bytes())
        keys=('stamp','line','cycles','open','lost')
        return (dst,{k:row[k] for k in keys}) if all(type(row[k]) is int and row[k]>=0 for k in keys) else None
    except (ValueError,KeyError,TypeError):
        return None


if __name__=='__main__':
    import sys
    with activate(Path(sys.argv[1]),progress=print) as data:
        print(json.dumps(data,ensure_ascii=False))
