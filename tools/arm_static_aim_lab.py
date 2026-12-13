"""Prepare and arm one finite camera experiment before requesting a client reload."""
import json,hashlib,shutil,argparse
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
SOURCE=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe')

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--moving',action='store_true')
    parser.add_argument('--inspect-motion',action='store_true',help='Explicitly repeat the bounded public motion-interface survey')
    args=parser.parse_args()
    if args.inspect_motion and not args.moving:raise ValueError('motion survey requires moving experiment')
    source=(ROOT/'sandbox/TelemetryProbe/Main.py').read_bytes();digest=hashlib.sha256(source).hexdigest()
    check=json.loads((ROOT/'output/probe-capture-limit-validation.json').read_text())
    if not check['passed'] or check['source_sha256']!=digest:raise ValueError('current capture bounds not validated')
    if (SOURCE/'Main.py').read_bytes()!=source:raise ValueError('install current probe before arming')
    if not (SOURCE/'pause.json').exists():raise ValueError('previous capture must be stopped before arming')
    identity=('moving-aim-' if args.moving else 'static-aim-')+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    folder=ROOT/'evidence/telemetry/trials'/identity;folder.mkdir()
    for name in ('fields.json','pause.json','paused-status.json','maintenance.json'):
        if (SOURCE/name).exists():shutil.copy2(SOURCE/name,folder/('before-'+name))
    fields=json.loads((ROOT/'sandbox/TelemetryProbe/fields.json').read_text(encoding='utf-8'))
    fields.update(revision=identity,include_diagnostics=False,include_port_progress=False,trace_limit=0,
        enable_projection_queries=True,enable_fast_projection=args.moving,inspect_ship_motion=args.inspect_motion,
        capture_limits={'id':identity,'purpose':'moving_aim_lab' if args.moving else 'static_aim_lab','wall_seconds':300,'samples':600,'start_when':'visible_enemy','wait_wall_seconds':300})
    staged=ROOT/'output/fire-control-trial-fields.json';staged.write_text(json.dumps(fields,indent=2))
    temp=SOURCE/'fields.tmp';temp.write_bytes(staged.read_bytes());temp.replace(SOURCE/'fields.json')
    (SOURCE/'maintenance.json').write_text('{}')
    previous=json.loads((ROOT/'output/fire-control-live-trial-plan.json').read_text(encoding='utf-8'))
    plan={'capture_id':identity,'build':'13699633','source_sha256':digest,'capture_limits':fields['capture_limits'],
        'staged_fields':str(staged),'staged_fields_sha256':hashlib.sha256(staged.read_bytes()).hexdigest(),
        'experiment':'moving_target_anchors' if args.moving else 'static_multi_target_anchors','camera_inputs_authorized':previous.get('camera_inputs_authorized') is True,
        'fast_projection_enabled':args.moving,
        'direct_motion_interface_inspection':args.inspect_motion,
        'authorization':previous.get('authorization'),'allowed_inputs':['shift','x','relative_mouse'],
        'navigation_allowed':False,'firing_allowed':False,'manual_restart_pending':True,'deployed':True,
        'status':'armed_waiting_for_client_reload','game_inputs_sent':0,'auto_pause_implemented':True,'auto_pause_live_verified':False}
    (ROOT/'output/fire-control-live-trial-plan.json').write_text(json.dumps(plan,indent=2))
    (ROOT/('output/moving-aim-lab-session.json' if args.moving else 'output/static-aim-lab-session.json')).write_text(json.dumps({'capture_id':identity,'state':'armed_waiting_for_client_reload','manual_restart_pending':True},indent=2))
    # Last step, before any ready message: a loaded paused probe needs a reload,
    # but the next client must not see the old pause flag.
    (SOURCE/'pause.json').unlink()
    if json.loads((SOURCE/'fields.json').read_text())['capture_limits']['id']!=identity or (SOURCE/'pause.json').exists():
        raise ValueError('arming verification failed')
    print(json.dumps({'capture_id':identity,'pause_removed_and_verified':True,'client_reload_required':True}))

if __name__=='__main__':main()
