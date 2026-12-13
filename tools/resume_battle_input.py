"""Return control to the current live runtime after an explicit operator handback."""
from datetime import datetime,timezone
import argparse,json,os
from pathlib import Path
from tempfile import NamedTemporaryFile

ROOT=Path(__file__).resolve().parents[1]


def request(root,capture,now):
    if not capture.startswith('asymmetric-battle-') or Path(capture).name!=capture:
        raise ValueError('explicit asymmetric capture required')
    status=json.loads((root/'output/live-battle-status.json').read_bytes())
    handoff=status.get('input_handoff') or {}
    context=handoff.get('context')
    if (status.get('capture_id')!=capture or status.get('state')!='running' or
            handoff.get('reason')!='observing_camera' or handoff.get('remaining_battle_read_only') is not False or
            not isinstance(context,list) or len(context)!=2 or not status.get('own_hp') or status['own_hp']<=0 or
            not 0<=(now-datetime.fromisoformat(status['updated_utc'])).total_seconds()<=2 or
            (root/'output/auto-task-stop.json').exists()):
        raise ValueError('fresh resumable own-ship handoff required')
    marker=dict(capture_id=capture,context=context,handoff_frame=handoff['source_frame'],
                requested_frame=status['source_frame'],requested_utc=now.isoformat())
    path=root/'evidence/telemetry/trials'/capture/'resume-input.json'
    with NamedTemporaryFile('w',dir=path.parent,encoding='utf8',delete=False) as f:
        json.dump(marker,f)
    os.replace(f.name,path)
    return marker


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('capture_id')
    ap.add_argument('--operator-returned-control',action='store_true',required=True)
    args=ap.parse_args()
    print(json.dumps(request(ROOT,args.capture_id,datetime.now(timezone.utc))))

