"""Re-encode finished battle sandbox replays into the lossless compact v2 format.

For each capture with ``battle-sandbox.jsonl`` and no ``battle-sandbox.jsonl.gz``: encode, decode every
frame and compare with the original, then write ``battle-sandbox.conversion.json`` (source/target
hashes).  The original is only removed with ``--remove-originals`` and only after a passing record;
``verify_archive`` accepts the converted file in place of the manifest entry via that record.
Never run against a capture that is still being written.
"""
import argparse
import json
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.archive_storage import digest
from wows_autopilot.sandbox_replay_codec import FORMAT,convert,verify_conversion

YOUNG_SECONDS=600


def compact(folder,*,remove=False):
    source=folder/'battle-sandbox.jsonl';target=folder/'battle-sandbox.jsonl.gz';proof=folder/'battle-sandbox.conversion.json'
    if (folder/'battle-sandbox.jsonl.zst').exists():return {'capture':folder.name,'skipped':'already uses zstd'}
    if not source.is_file():return {'capture':folder.name,'skipped':'no plain replay'}
    if time.time()-source.stat().st_mtime<YOUNG_SECONDS:return {'capture':folder.name,'skipped':'recently written'}
    if not target.exists():
        temporary=folder/'battle-sandbox.jsonl.gz.partial'
        if temporary.exists():temporary.unlink()
        before=(source.stat().st_size,source.stat().st_mtime_ns)
        frames=convert(source,temporary)
        check=verify_conversion(source,temporary)
        if (source.stat().st_size,source.stat().st_mtime_ns)!=before:
            temporary.unlink();return {'capture':folder.name,'error':'source changed during conversion'}
        if not check['equal']:
            temporary.unlink();return {'capture':folder.name,'error':'decoded replay differs','detail':check}
        temporary.rename(target)
        proof.write_text(json.dumps({'format':FORMAT,'source':source.name,'target':target.name,
            'source_sha256':digest(source),'source_bytes':source.stat().st_size,
            'target_sha256':digest(target),'target_bytes':target.stat().st_size,
            'frames':frames,'verified_equal':True,'verification':'every frame decoded and compared as JSON values',
            'converted_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())},indent=2),encoding='utf8')
    report=json.loads(proof.read_text(encoding='utf8')) if proof.is_file() else {}
    result={'capture':folder.name,'source_bytes':source.stat().st_size,'target_bytes':target.stat().st_size,
            'verified_equal':report.get('verified_equal') is True}
    if remove:
        if (result['verified_equal'] and report.get('source_sha256')==digest(source)
                and report.get('target_sha256')==digest(target)):
            source.unlink();result['original_removed']=True
        else:result['original_removed']=False
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture',action='append',default=[])
    parser.add_argument('--remove-originals',action='store_true')
    args=parser.parse_args()
    trials=ROOT/'evidence/telemetry/trials'
    folders=[trials/c for c in args.capture] if args.capture else sorted(p.parent for p in trials.glob('*/battle-sandbox.jsonl'))
    total_in=total_out=0
    for folder in folders:
        result=compact(folder,remove=args.remove_originals)
        print(json.dumps(result,ensure_ascii=False),flush=True)
        total_in+=result.get('source_bytes',0);total_out+=result.get('target_bytes',0)
    print(json.dumps({'source_bytes':total_in,'target_bytes':total_out}),flush=True)


if __name__=='__main__':main()
