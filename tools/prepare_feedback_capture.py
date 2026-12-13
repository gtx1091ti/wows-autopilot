"""Stage an approved read-only feedback capture; never installs/reloads or inputs."""
import argparse,json,hashlib,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.run_director_training import SOURCE,next_battle_fields,source_hashes
from wows_autopilot.battle_archive import snapshot_sources,snapshot_installed_probe


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--plan',type=Path,required=True)
    ap.add_argument('--execute',action='store_true');ap.add_argument('--approved-plan-sha256',required=True);args=ap.parse_args()
    plan=json.loads(args.plan.read_text(encoding='utf8'))
    if not args.execute or hashlib.sha256(args.plan.read_bytes()).hexdigest()!=args.approved_plan_sha256:raise ValueError('explicit approved plan identity required')
    if plan['input_limits']!={'keyboard':0,'mouse':0,'camera':0,'weapons':0}:raise ValueError('read-only plan required')
    pending=ROOT/'sandbox/TelemetryProbe/Main.py'
    if any(hashlib.sha256(p.read_bytes()).hexdigest()!=plan['probe_source_sha256'] for p in (pending,SOURCE/'Main.py')):raise ValueError('approved probe must be installed first')
    paused=json.loads((SOURCE/'paused-status.json').read_text(encoding='utf8'))
    if not (SOURCE/'pause.json').exists() or paused.get('state')!='paused' or paused.get('feedback_capture_protocol')!=1:raise ValueError('new probe must be loaded and paused before staging')
    if paused.get('loaded_source_sha256') != plan['probe_source_sha256']:
        raise ValueError('loaded probe hash missing or mismatched in pause receipt')
    identity=plan['capture_id'];folder=ROOT/'evidence/telemetry/trials'/identity
    if folder.exists():raise ValueError('capture already staged')
    folder.mkdir();(folder/'plan.json').write_bytes(args.plan.read_bytes())
    (folder/'initial-pause-receipt.json').write_text(json.dumps(paused,indent=2),encoding='utf8')
    config=json.loads((ROOT/'sandbox/TelemetryProbe/fields.json').read_text(encoding='utf8'))
    config.update(next_battle_fields(paused,identity))
    config.update(revision=identity,wait_for_battle_shown=True,record_battle_journal=True,capture_feedback_events=True,
        terminal_tail=plan['terminal_tail'],capture_limits=plan['capture_limits'],include_diagnostics=False,
        include_port_progress=False,inspect_ship_motion=False,enable_projection_queries=False,enable_fast_projection=False)
    if 'post_battle_event_seconds' in plan:config['post_battle_event_seconds']=plan['post_battle_event_seconds']
    fields=folder/'fields.json';fields.write_text(json.dumps(config,indent=2),encoding='utf8')
    (SOURCE/'fields.json').write_bytes(fields.read_bytes())
    binding={'capture_id':identity,'source_sha256':plan['probe_source_sha256'],'staged_fields_sha256':hashlib.sha256(fields.read_bytes()).hexdigest()}
    snapshot_sources(ROOT,folder,list(source_hashes())+['sandbox/TelemetryProbe/Main.py',args.plan.resolve().relative_to(ROOT).as_posix()])
    snapshot_installed_probe(SOURCE,folder,binding)
    (SOURCE/'pause.json').unlink()
    print(json.dumps({'capture_id':identity,'awaiting_user_manual_battle':True,'gameplay_inputs':0,'folder':str(folder)}))


if __name__=='__main__':main()
