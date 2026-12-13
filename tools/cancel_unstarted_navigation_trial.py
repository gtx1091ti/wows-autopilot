"""Cancel an unused staged experiment without replacing immutable snapshots."""
import json,sys
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.run_director_training import SOURCE


def main():
    path=ROOT/'output/fire-control-live-trial-plan.json';plan=json.loads(path.read_text(encoding='utf8'));identity=plan['capture_id']
    folder=ROOT/'evidence/telemetry/trials'/identity
    fields=json.loads((SOURCE/'fields.json').read_text(encoding='utf8'))
    used=json.loads((SOURCE/'capture-used.json').read_text(encoding='utf8'))
    paused=json.loads((SOURCE/'paused-status.json').read_text(encoding='utf8'))
    if (fields['capture_limits']['id']!=identity or used.get('id')==identity or
        (SOURCE/('journal-'+identity+'-status.json')).exists() or any(folder.glob('*.jsonl')) or
        paused.get('state')!='paused' or paused.get('sampling_active') is not False):
        raise ValueError('only an unused staged capture with acknowledged inactive sampling can be cancelled')
    record={'capture_id':identity,'state':'cancelled_before_start','reason':'controller revision after offline preflight',
            'utc':datetime.now(timezone.utc).isoformat(),'native_inputs':0,'capture_budget_extended':False}
    (folder/'preflight-cancelled.json').write_text(json.dumps(record,indent=2),encoding='utf8')
    (SOURCE/'pause.json').write_text(json.dumps({'state':'paused','capture_id':identity,'reason':record['reason']},indent=2),encoding='utf8')
    plan['status']='cancelled_before_start';path.write_text(json.dumps(plan,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(record))


if __name__=='__main__':main()
