"""Cancel a named asymmetric capture that has been staged but has never started."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.run_director_training import SOURCE
from wows_autopilot.battle_status import publish_waiting

def write_json(path,value):
    with NamedTemporaryFile('w',encoding='utf8',dir=path.parent,delete=False) as f:
        json.dump(value,f,ensure_ascii=False,indent=2)
    Path(f.name).replace(path)

def cancel(identity,root=ROOT,source=SOURCE):
    if not identity.startswith('asymmetric-battle-') or Path(identity).name!=identity:
        raise ValueError('exact asymmetric capture ID required')
    def read(p):return json.loads(p.read_bytes())
    path=root/'output/asymmetric-battle-staged-plan.json'
    plan=read(path)
    folder=root/'evidence/telemetry/trials'/identity
    marker=source/'pause.json'
    archived=folder/'preflight-cancelled.json'
    def unused():
        paused=read(source/'paused-status.json')
        fields=read(source/'fields.json')
        inactive=paused.get('sampling_active') is False
        # On first load the probe registers lifecycle events only. Bind its
        # distinct receipt to this stage before accepting the absent sample loop.
        arm=fields.get('arm_current_battle') or fields.get('arm_next_battle') or {}
        fresh=('sampling_active' not in paused and paused.get('sampling_callback_registered') is False
            and paused.get('event_rearm_protocol')==1 and paused.get('session') and not paused.get('capture_limits')
            and arm==dict(previous_session=paused['session'],previous_capture_id=None,capture_id=identity)
            and paused.get('loaded_source_sha256') and paused['loaded_source_sha256']==plan.get('source_sha256'))
        used=source/'capture-used.json'
        if (plan.get('capture_id')!=identity or fields['capture_limits']['id']!=identity
            or (used.exists() and read(used).get('id')==identity) or (not used.exists() and not fresh)
            or (folder/'port-queue-attempt.json').exists()
            or (source/('journal-'+identity+'-status.json')).exists()
            or any(folder.glob('*.jsonl*')) or (folder/'asymmetric-bound-plan.json').exists()
            or not folder.is_dir() or paused.get('state')!='paused' or not (inactive or fresh)
            or (root/'output/wp-reports/desktop.lock').exists()):
            raise ValueError('capture identity, unused status or inactive sampling not verified')
    unused()
    if marker.exists() and read(marker).get('capture_id')!=identity:raise ValueError('pause belongs to another capture')
    record=read(archived) if archived.exists() else dict(capture_id=identity,state='cancelled_before_start',
        reason='unused asymmetric preflight superseded',utc=datetime.now(timezone.utc).isoformat(),native_inputs=0,capture_budget_extended=False)
    if record.get('capture_id')!=identity or record.get('state')!='cancelled_before_start':raise ValueError('unexpected archive marker')
    write_json(marker,dict(state='paused',capture_id=identity,reason=record['reason']))
    unused()
    write_json(archived,record)
    plan=read(path)
    if plan.get('capture_id')!=identity:raise ValueError('staged plan replaced')
    plan['status']='cancelled_before_start';write_json(path,plan)
    publish_waiting(root/'output/live-battle-status.json',identity,cancelled=True)
    return record

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('capture_id')
    print(json.dumps(cancel(parser.parse_args().capture_id)))
