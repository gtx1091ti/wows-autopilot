"""Stage one approved navigation experiment and archive the final pause receipt."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools import run_navigation_calibration as calibration
from tools.run_director_training import SOURCE,next_battle_fields
from wows_autopilot.battle_archive import snapshot_sources,snapshot_installed_probe,collect_probe_journal
from wows_autopilot.archive_storage import compress_finished_battle


def read(path):
    return json.loads(path.read_bytes())


def write(path,data):
    path.write_text(json.dumps(data,indent=2,allow_nan=False),encoding='utf8')


def verify(plan_path,expected):
    if hashlib.sha256(plan_path.read_bytes()).hexdigest()!=expected:
        raise ValueError('plan fingerprint mismatch')
    p=read(plan_path)
    for name,digest in p['source_hashes'].items():
        if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=digest:
            raise ValueError('changed frozen dependency: '+name)
    if p['capture_limits']['id']!=p['capture_id'] or p['capture_limits']['purpose']!='full_battle_training':
        raise ValueError('capture binding mismatch')
    if p['room']['opponents']!=1 or p['input_keys']!=['w','s','q','e']:
        raise ValueError('expected one passive bot and navigation only')
    return p


def run(plan_path,expected):
    p=verify(plan_path,expected);cid=p['capture_id']
    lock=read(ROOT/'output/wp-reports/desktop.lock')
    if lock.get('owner')!='codex-live' or lock.get('capture_id')!=cid:
        raise ValueError('owned live lock required')
    paused=read(SOURCE/'paused-status.json');probe=p['probe_source_sha256']
    if (not (SOURCE/'pause.json').exists() or paused.get('state')!='paused' or
            paused.get('loaded_source_sha256')!=probe or hashlib.sha256((SOURCE/'Main.py').read_bytes()).hexdigest()!=probe):
        raise ValueError('loaded paused probe mismatch')
    folder=ROOT/'evidence/telemetry/trials'/cid;folder.mkdir(exist_ok=False)
    (folder/'plan.json').write_bytes(plan_path.read_bytes());write(folder/'initial-pause-receipt.json',paused)
    fields=read(ROOT/'sandbox/TelemetryProbe/fields.json')
    fields.update(next_battle_fields(paused,cid),revision=cid,wait_for_battle_shown=True,record_battle_journal=True,
                  enable_projection_queries=False,enable_fast_projection=False,capture_limits=p['capture_limits'],
                  capture_feedback_events=False)
    write(folder/'fields.json',fields)
    snapshot_sources(ROOT,folder,p['source_hashes'].keys())
    (SOURCE/'fields.json').write_bytes((folder/'fields.json').read_bytes())
    snapshot_installed_probe(SOURCE,folder,dict(capture_id=cid,source_sha256=probe,
        staged_fields_sha256=hashlib.sha256((folder/'fields.json').read_bytes()).hexdigest()))
    try:
        (SOURCE/'pause.json').unlink()
        if p['program']=='shore_contact':
            from tools.run_shore_measurement import run as run_shore
            run_shore(p,folder)
        else:
            calibration.main(['--execute','--capture',cid,'--run-name',p['program'],'--program',p['program'],
                              '--wait-seconds','300',*p['program_args']],frozen_plan=p)
    finally:
        write(SOURCE/'pause.json',dict(reason='frozen_navigation_finished',capture_id=cid))
        deadline=time.monotonic()+8
        while time.monotonic()<deadline:
            try:
                receipt=read(SOURCE/'paused-status.json')
            except (OSError,ValueError):
                time.sleep(.1);continue
            if ((receipt.get('capture_limits') or {}).get('id')==cid and receipt.get('state')=='paused'
                    and receipt.get('sampling_active') is False and receipt.get('loaded_source_sha256')==probe):
                write(folder/'end-pause-receipt.json',receipt)
                binding=receipt.get('battle_journal',{}).get('binding',{})
                report=collect_probe_journal(SOURCE,folder,cid,(receipt['session'],binding.get('battle_serial')))
                write(folder/'journal-verification.json',report)
                if not report.get('published_sample_coverage_verified'):
                    raise RuntimeError('capture coverage unverified')
                compress_finished_battle(folder,SOURCE)
                break
            time.sleep(.1)
        else:
            raise RuntimeError('matching final pause receipt unavailable')
    result=read(folder/(p['program']+'-summary.json'))
    if result.get('failure') or not result.get('stopped_verified'):
        raise RuntimeError('training ended without passing: '+str(result.get('failure')))


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--plan',type=Path,required=True);ap.add_argument('--approved-plan-sha256',required=True)
    ap.add_argument('--execute',action='store_true');args=ap.parse_args()
    if args.execute:
        run(args.plan,args.approved_plan_sha256)
    else:
        print(verify(args.plan,args.approved_plan_sha256)['capture_id'])
