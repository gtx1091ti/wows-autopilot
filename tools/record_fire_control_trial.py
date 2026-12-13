"""Record an explicitly armed trial. No keyboard/mouse or process manipulation."""
import json,time,hashlib,argparse
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
SOURCE=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe')

def read(path):
    try:return json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError):return None

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--resume-empty',action='store_true');parser.add_argument('--wait-seconds',type=int,default=900);args=parser.parse_args()
    if not 60<=args.wait_seconds<=3600:raise ValueError('invalid initial wait bound')
    plan=read(ROOT/'output/fire-control-live-trial-plan.json');identity=plan['capture_id']
    limits=plan['capture_limits'];duration=limits['wall_seconds']
    ceiling=300 if limits.get('purpose') in ('static_aim_lab','moving_aim_lab') else 90
    if not 0<duration<=ceiling:raise ValueError('invalid recorder duration')
    if not identity or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in identity):raise ValueError('invalid capture ID')
    out=ROOT/'evidence/telemetry/trials'/identity;out.mkdir(parents=True,exist_ok=True)
    (out/'plan.json').write_text(json.dumps(plan,indent=2),encoding='utf-8')
    existing=(out/'frames.jsonl').exists()
    if existing and not (args.resume_empty and (out/'frames.jsonl').stat().st_size==0):raise ValueError('trial recording already exists')
    started=time.monotonic();first=None;seen=set();session=None;reason='waiting_timeout'
    with (out/'frames.jsonl').open('a' if existing else 'x',encoding='utf-8') as log:
        while first is not None or time.monotonic()-started<args.wait_seconds:
            frame=read(SOURCE/'snapshot.json')
            if frame and (frame.get('probe_sampling',{}).get('capture_limits') or {}).get('id')==identity:
                key=(frame.get('session'),frame.get('battle_serial'),frame.get('sequence'))
                if key not in seen:
                    if first is None:first=time.monotonic();session=frame['session'];print('capture_started',flush=True)
                    seen.add(key);log.write(json.dumps(frame,ensure_ascii=False)+'\n');log.flush()
            ack=read(SOURCE/'paused-status.json')
            if ack and (ack.get('capture_limits') or {}).get('id')==identity and ack.get('sampling_active') is False:
                (out/'pause-status.json').write_text(json.dumps(ack,indent=2));reason=ack.get('reason','paused');break
            if first is not None and time.monotonic()-first>duration+5:
                (SOURCE/'pause.json').write_text(json.dumps({'state':'paused','reason':'external_trial_timeout','resume_requires_user_confirmation':True}))
                reason='external_trial_timeout';break
            time.sleep(.1)
    # A recorder timing out before its first frame must not disarm the pending
    # client-side capture or pause an unrelated session. Probe limits remain.
    summary={'capture_id':identity,'records':len(seen),'session':session,'reason':reason,'directory':str(out),
             'finished_utc':datetime.now(timezone.utc).isoformat(),'game_inputs_sent_by_recorder':0}
    (out/'recorder-summary.json').write_text(json.dumps(summary,indent=2));print(json.dumps(summary),flush=True)

if __name__=='__main__':main()
