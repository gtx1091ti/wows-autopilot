"""Offline CLI: inspect recorded JSONL, pause acknowledgment and action notes."""
import argparse,hashlib,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.fire_trial_validation import inspect_capture


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--frames',type=Path,required=True)
    parser.add_argument('--pause-status',type=Path,required=True)
    parser.add_argument('--actions',type=Path)
    parser.add_argument('--plan',type=Path,default=ROOT/'output/fire-control-live-trial-plan.json')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();plan=json.loads(args.plan.read_text(encoding='utf-8'))
    schema=json.loads((ROOT/'assets/ui'/plan['build']/'weapon-ui-schema.json').read_text())
    bundle=json.loads((ROOT/'assets/parameters'/plan['build']/'PGSB210_Schlieffen.json').read_text())
    ammo_names={ammo for key,mount in bundle['raw_ship']['A_Artillery'].items() if key.startswith('HP_') and isinstance(mount,dict)
                for ammo in mount.get('ammoList',[])}
    allowed={bundle['ammunition'][name]['id'] for name in ammo_names}
    payload=args.frames.read_bytes();frames=[json.loads(line) for line in payload.splitlines() if line.strip()]
    pause=json.loads(args.pause_status.read_text(encoding='utf-8'))
    actions=json.loads(args.actions.read_text(encoding='utf-8')) if args.actions else []
    result=inspect_capture(frames,schema,capture_id=plan['capture_id'],ship_parameter_id=bundle['parameter_id'],
                           allowed_ammo_ids=allowed,pause_status=pause,actions=actions)
    result.update(source_jsonl_sha256=hashlib.sha256(payload).hexdigest(),source_jsonl=str(args.frames.resolve()),
                  plan_sha256=hashlib.sha256(args.plan.read_bytes()).hexdigest())
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k not in ('records','controlled_lock_pairs')},indent=2))
    return 0 if result['trial_steps_supported'] else 2


if __name__=='__main__':raise SystemExit(main())
