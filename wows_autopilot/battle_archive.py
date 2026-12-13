"""Immutable per-run source snapshots and verifiable file hashes; no game inputs."""
import hashlib
import json
from pathlib import Path
import shutil
import re
import os
import stat
import uuid


def collect_probe_journal(source,folder,capture_id,context=None):
    source=Path(source);folder=Path(folder)
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',capture_id):raise ValueError('invalid capture id')
    status_path=source/('journal-'+capture_id+'-status.json')
    if not status_path.exists():return {'state':'journal_unavailable','whole_battle_coverage_claimed':False}
    status=json.loads(status_path.read_text(encoding='utf8'));binding=status.get('binding') or {}
    if binding.get('capture_id')!=capture_id or (context is not None and
        (binding.get('session'),binding.get('battle_serial'))!=tuple(context)):
        raise ValueError('journal context differs from requested battle')
    checks={};first_elapsed=None
    for stream,index_key in (('full','sequence'),('projection','projection_tick')):
        path=source/('journal-'+capture_id+'-'+stream+'.jsonl')
        target=folder/('probe-journal-'+stream+'.jsonl')
        if target.exists():raise ValueError('journal archive already exists')
        shutil.copy2(path,target);count=0;last=None;first=None;valid=True
        with target.open(encoding='utf8') as handle:
            for line in handle:
                try:row=json.loads(line)
                except ValueError:valid=False;break
                index=row.get(index_key)
                identity=(row.get('session'),row.get('battle_serial'))
                capture=(row.get('probe_sampling',{}).get('capture_limits') or {}).get('id') if stream=='full' else row.get('capture_id')
                if identity!=(binding.get('session'),binding.get('battle_serial')) or capture!=capture_id or type(index) is not int or (last is not None and index<=last):
                    valid=False;break
                if first is None:
                    first=index
                    if stream=='full':
                        timers=row.get('components',{}).get('global',{}).get('battleTimer',[])
                        if isinstance(timers,list) and len(timers)==1:first_elapsed=timers[0].get('data',{}).get('battleTime')
                last=index;count+=1
        expected=(status.get('streams') or {}).get(stream) or {}
        checks[stream]={'rows':count,'first_index':first,'last_index':last,'ordered_and_bound':valid,
            'matches_status':count==expected.get('appended_count')==expected.get('published_count') and
                first==expected.get('first_appended_index') and last==expected.get('last_appended_index'),
            'source_stable_during_copy':digest(path)==digest(target)}
    terminal=status.get('terminal_feedback') or {}
    if terminal.get('file'):
        expected_name='terminal-journal-'+capture_id+'.jsonl'
        if terminal['file']!=expected_name:raise ValueError('unexpected terminal journal path')
        source_terminal=source/expected_name;target_terminal=folder/'probe-terminal-feedback.jsonl'
        if target_terminal.exists():raise ValueError('terminal journal archive already exists')
        shutil.copy2(source_terminal,target_terminal);count=0;valid=True;last=0
        with target_terminal.open(encoding='utf8') as stream:
            for line in stream:
                row=json.loads(line);index=row.get('terminal_frame')
                if (row.get('capture_id')!=capture_id or (row.get('session'),row.get('battle_serial'))!=(binding.get('session'),binding.get('battle_serial')) or
                    index!=last+1 or row.get('gameplay_inputs') is not False):valid=False
                last=index;count+=1
        checks['terminal']={'rows':count,'first_index':1 if count else None,'last_index':last if count else None,
            'ordered_and_bound':valid,'matches_status':count==terminal.get('frames') and count<=terminal['limits']['max_frames'],
            'source_stable_during_copy':digest(source_terminal)==digest(target_terminal)}
    shutil.copy2(status_path,folder/'probe-journal-status.json')
    stable_status=json.loads(status_path.read_text(encoding='utf8'))==status
    complete=status.get('state')=='closed' and status.get('published_sample_coverage_complete') is True and stable_status and all(
        all(v[k] for k in ('ordered_and_bound','matches_status','source_stable_during_copy')) for v in checks.values())
    result={'state':'journal_archived','capture_id':capture_id,'checks':checks,
        'published_sample_coverage_verified':complete,'first_battle_elapsed_seconds':first_elapsed,
        'battle_opening_observed':type(first_elapsed) in (int,float) and 0<=first_elapsed<=2,
        'close_reason':status.get('close_reason'),'whole_battle_coverage_claimed':False,
        'limitation':'Published samples only; full battle duration and outcome need independent boundary evidence.'}
    (folder/'probe-journal-review.json').write_text(json.dumps(result,indent=2),encoding='utf8')
    return result

def digest(path):
    with Path(path).open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def link_content_snapshot(data,target,object_root):
    """Immutable bytes shared across captures; never hard-link working sources."""
    target=Path(target);identity=hashlib.sha256(data).hexdigest();blob=Path(object_root)/identity[:2]/identity
    if target.exists():raise ValueError('source snapshot already exists')
    blob.parent.mkdir(parents=True,exist_ok=True);target.parent.mkdir(parents=True,exist_ok=True)
    if not blob.exists():
        temporary=blob.parent/(identity+'.'+uuid.uuid4().hex+'.pending')
        try:
            with temporary.open('xb') as stream:stream.write(data)
            try:os.link(temporary,blob)
            except FileExistsError:pass
        finally:
            if temporary.exists():temporary.unlink()
    if digest(blob)!=identity:raise ValueError('content-addressed source object corrupted')
    os.chmod(blob,stat.S_IREAD)
    os.link(blob,target)
    return {'sha256':identity,'bytes':len(data),'storage':'content-addressed-hardlink'}

def snapshot_installed_probe(source,folder,plan):
    source=Path(source);folder=Path(folder)
    payloads={name:(source/name).read_bytes() for name in ('Main.py','fields.json')}
    hashes={name:hashlib.sha256(data).hexdigest() for name,data in payloads.items()}
    fields=json.loads(payloads['fields.json'].decode('utf8'))
    if (hashes['Main.py']!=plan['source_sha256'] or hashes['fields.json']!=plan['staged_fields_sha256'] or
            (fields.get('capture_limits') or {}).get('id')!=plan['capture_id']):
        raise ValueError('installed probe differs from the staged capture')
    target=folder/'installed-probe';target.mkdir(exist_ok=False)
    object_root=(folder.parents[2] if folder.parent.name=='trials' and folder.parent.parent.name=='telemetry' else folder.parent)/'source-objects'
    for name,data in payloads.items():link_content_snapshot(data,target/name,object_root)
    return {'source_directory':str(source),'sha256':hashes,'scope':'installed files at runner startup',
        'storage':'content-addressed-hardlink',
        'loaded_client_code_independently_verified':False}

def snapshot_sources(root,folder,paths):
    root=Path(root).resolve();folder=Path(folder).resolve();manifest={}
    for name in sorted(set(paths)):
        source=(root/name).resolve()
        relative=source.relative_to(root)
        if not source.is_file():raise ValueError('required archive source missing: '+str(relative))
        target=folder/'source-snapshot'/relative
        target.parent.mkdir(parents=True,exist_ok=True)
        if target.exists():raise ValueError('source snapshot already exists')
        manifest[relative.as_posix()]=link_content_snapshot(source.read_bytes(),target,root/'evidence/source-objects')
    (folder/'source-snapshot-index.json').write_text(json.dumps(manifest,indent=2),encoding='utf8')
    return manifest

def finalize_archive(folder):
    folder=Path(folder).resolve();files={}
    if (folder/'battle-archive-manifest.json').exists():raise ValueError('archive manifest already finalized')
    for path in sorted(folder.rglob('*')):
        if path.is_file() and path.name!='battle-archive-manifest.json':
            files[path.relative_to(folder).as_posix()]={'sha256':digest(path),'bytes':path.stat().st_size}
    result={'schema':1,'capture_id':folder.name,'files':files,
        'time_alignment':'raw world sequence/game_clock; decision sourceSequence; input source/observed sequence and game clock',
        'complete_battle_coverage_proven':False,
        'coverage_note':'Verify first battle-time observation and terminal evidence; a finalized run can be partial or interrupted.',
        'prediction_is_observation':False,'native_inputs_from_archiver':0}
    (folder/'battle-archive-manifest.json').write_text(json.dumps(result,indent=2),encoding='utf8')
    return result

def verify_archive(folder):
    folder=Path(folder).resolve();manifest=json.loads((folder/'battle-archive-manifest.json').read_text(encoding='utf8'))
    mismatches=[];converted={};conversion_files=set()
    for relative,record in manifest['files'].items():
        path=(folder/relative).resolve()
        if not path.is_relative_to(folder):raise ValueError('archive path leaves capture directory')
        if path.is_file():
            if digest(path)!=record['sha256']:mismatches.append(relative)
            continue
        proof=lossless_conversion(folder,relative,record)
        if proof:converted[relative]=proof['target'];conversion_files.update((proof['target'],proof['record']))
        else:mismatches.append(relative)
    for relative,record in manifest['files'].items():
        # a converted copy that sits beside its still-present original is also accounted for
        proof=lossless_conversion(folder,relative,record) if (folder/relative).is_file() else None
        if proof:conversion_files.update((proof['target'],proof['record']))
    present={p.relative_to(folder).as_posix() for p in folder.rglob('*') if p.is_file() and p.name!='battle-archive-manifest.json'}
    return {'capture_id':manifest['capture_id'],'files_checked':len(manifest['files']),
        'hashes_match':not mismatches,'mismatches':mismatches,'converted_lossless':converted,
        'unlisted_files':sorted(present-set(manifest['files'])-conversion_files),
        'coverage_scope':'listed files only; later supplemental files are reported separately',
        'complete_battle_coverage_proven':manifest['complete_battle_coverage_proven']}


CONVERSION_RECORDS={'battle-sandbox.jsonl':('battle-sandbox.jsonl.gz','battle-sandbox.conversion.json')}


def lossless_conversion(folder,relative,record):
    """A manifest file replaced by a verified lossless re-encoding (see tools/compact_sandbox_replays.py)."""
    names=CONVERSION_RECORDS.get(relative)
    if not names:return None
    target,proof=(folder/names[0]),(folder/names[1])
    if not (target.is_file() and proof.is_file()):return None
    report=json.loads(proof.read_text(encoding='utf8'))
    if (report.get('verified_equal') is not True or report.get('source_sha256')!=record['sha256'] or
            report.get('source')!=relative or report.get('target')!=names[0] or report.get('target_sha256')!=digest(target)):
        return None
    return {'target':names[0],'record':names[1]}
