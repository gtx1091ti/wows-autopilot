"""Read-only F12/focus/deadline monitor. It has no input-emission calls."""
import argparse,json,hashlib,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.run_director_training import SOURCE
from wows_autopilot.windows_input import Win32Backend,WindowBinding


def monitor(plan,guard,read,pause,clock=time.monotonic,sleep=time.sleep):
    deadline=clock()+plan['maximum_total_wall_seconds'];reason='watch_deadline';context=None
    try:
        while clock()<deadline:
            guard.assert_target() # read-only checks, including F12; never .send()
            status=read('paused-status.json') or {}
            if status.get('state')=='paused' and (status.get('capture_limits') or {}).get('id')==plan['capture_id']:
                actual=status.get('loaded_source_sha256')
                if not actual or actual!=plan['probe_source_sha256']:
                    return {'state':'binding_mismatch','loaded_source_sha256':actual,'pause_receipt':status,'gameplay_inputs':0,'ship_stop_confirmed':False}
                return {'state':'probe_paused','loaded_source_sha256':actual,'pause_receipt':status,'reason':status.get('reason'),'gameplay_inputs':0,'ship_stop_confirmed':False}
            frame=read('snapshot.json') or {}
            if ((frame.get('probe_sampling') or {}).get('capture_limits') or {}).get('id')==plan['capture_id']:
                key=(frame.get('session'),frame.get('battle_serial'))
                if context is not None and key!=context:raise ValueError('capture battle context changed')
                context=key
                rows=((frame.get('components') or {}).get('global') or {}).get('battleInfo') or []
                if not isinstance(rows,list) or len(rows)!=1:raise ValueError('battle mode binding unavailable')
                info=rows[0].get('data') or {}
                if info.get('battleType')!=plan['required_battle_type']:raise ValueError('unexpected battle mode')
                if plan['required_battle_type']=='EventBattle' and info.get('battleTypeGameParamsId')!=4266503088:raise ValueError('asymmetric parameter binding unavailable')
            sleep(.1)
    except Exception as error:reason=type(error).__name__+': '+str(error)
    pause({'state':'paused','capture_id':plan['capture_id'],'reason':'read_only_watch: '+reason})
    return {'state':'pause_requested','reason':reason,'gameplay_inputs':0,'ship_stop_confirmed':False}


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--plan',type=Path,required=True);ap.add_argument('--execute',action='store_true')
    ap.add_argument('--approved-plan-sha256',required=True);args=ap.parse_args()
    if not args.execute or hashlib.sha256(args.plan.read_bytes()).hexdigest()!=args.approved_plan_sha256:raise ValueError('approved read-only plan identity required')
    plan=json.loads(args.plan.read_text(encoding='utf8'));lock=json.loads((ROOT/'output/wp-reports/desktop.lock').read_text())
    if lock.get('owner')!='codex-live' or lock.get('capture_id')!=plan['capture_id']:raise ValueError('owned live desktop lock required')
    guard=Win32Backend(WindowBinding(**json.loads((ROOT/'evidence/live-window.json').read_text()))).after_client_reload()
    def read(name):
        try:return json.loads((SOURCE/name).read_text(encoding='utf8'))
        except (OSError,ValueError):return None
    def pause(value):(SOURCE/'pause.json').write_text(json.dumps(value,indent=2),encoding='utf8')
    result=monitor(plan,guard,read,pause);result['capture_id']=plan['capture_id']
    folder=ROOT/'evidence/telemetry/trials'/plan['capture_id'];(folder/'read-only-watch-summary.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result))
    # Operator retains the desktop lock until manual stop/end and probe pause
    # are confirmed. This monitor never stops the user's ship or releases keys.


if __name__=='__main__':main()
