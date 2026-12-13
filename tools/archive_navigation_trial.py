"""Archive a finished bounded navigation run after probe closure."""
import argparse,json,shutil
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.battle_archive import collect_probe_journal,finalize_archive,verify_archive
from wows_autopilot.archive_storage import compress_finished_battle
SOURCE=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe')


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('capture');ap.add_argument('run');ap.add_argument('--review',type=Path,required=True);args=ap.parse_args()
    folder=(ROOT/'evidence/telemetry/trials'/args.capture).resolve()
    if folder.parent!=ROOT/'evidence/telemetry/trials':raise ValueError('capture must name one existing trial')
    summary=json.loads((folder/(args.run+'-summary.json')).read_text(encoding='utf8'))
    status=json.loads((SOURCE/('journal-'+args.capture+'-status.json')).read_text(encoding='utf8'))
    if status['state']!='closed':raise ValueError('probe journal must be closed')
    for suffix in ('.json','.png'):
        source=args.review.with_suffix(suffix)
        if source.exists():shutil.copy2(source,folder/source.name)
    shutil.copy2(folder/(args.run+'-sandbox.jsonl'),folder/'battle-sandbox.jsonl')
    case={'case':args.run,'native_completed_without_failure':summary['failure'] is None,
          'stopped_verified':summary['stopped_verified'],'failure':summary['failure'],
          'navigation_inputs':summary['actions'],'weapon_fire_inputs':summary['weapon_fire_inputs'],
          'route_results':summary.get('route_results'),'heading_capture_results':summary.get('heading_capture_results'),
          'program_name':summary.get('program_name'),'scope':'This recorded navigation experiment only; not general map or ship verification.'}
    (folder/'case-review.json').write_text(json.dumps(case,indent=2),encoding='utf8')
    print(collect_probe_journal(SOURCE,folder,args.capture,summary['context'][:2]))
    finalize_archive(folder);print(verify_archive(folder));result=compress_finished_battle(folder,SOURCE)
    print({k:result[k] for k in ('saved_bytes','verified_files','errors')})


if __name__=='__main__':main()
