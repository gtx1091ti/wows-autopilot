"""Read archived asymmetric summaries; write sidecars without altering archives."""
import argparse,json,sys
from collections import Counter
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.battle_outcome import write_outcome,build_outcome,digest


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--source-root',type=Path,default=ROOT/'evidence/telemetry/trials')
    ap.add_argument('--output-root',type=Path,default=ROOT/'output/battle-outcomes');args=ap.parse_args()
    src=args.source_root.resolve();out=args.output_root.resolve()
    if out==src or src in out.parents:raise ValueError('retrospective sidecars must not alter immutable evidence directories')
    annotation_path=ROOT/'output/last-asymmetric-fixes-review.json'
    annotation=json.loads(annotation_path.read_text(encoding='utf8')) if annotation_path.exists() else {}
    annotation={k:annotation[k] for k in ('capture_id','manual_takeover_confirmed') if k in annotation}
    if annotation:annotation.update(source=str(annotation_path),sha256=digest(annotation_path))
    results=[];labels=Counter();checked=0
    for folder in sorted(src.glob('asymmetric-battle-*')):
        if not folder.is_dir():continue
        source=folder/'director-training-summary.json';manifest=folder/'battle-archive-manifest.json'
        before={p:digest(p) for p in (source,manifest) if p.exists()}
        target=out/folder.name/'battle-outcome.json'
        if source.exists():result=write_outcome(source,target,manual_annotation=annotation)
        else:
            result=build_outcome({'capture_id':folder.name},summary_source=source,summary_sha256=None)
            target.parent.mkdir(parents=True,exist_ok=True);target.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
        if any(digest(p)!=sha for p,sha in before.items()):raise RuntimeError('source evidence changed while backfilling')
        checked+=len(before);labels.update(r['code'] for r in result['classification'])
        results.append({'capture_id':folder.name,'outcome':target.relative_to(out).as_posix(),'summary_present':source.exists(),
            'result':result['result']['value'],'labels':[r['code'] for r in result['classification']],
            'manual_takeover_confirmed':result['automation']['manual_takeover_confirmed']})
    index={'captures':len(results),'classified_or_explicitly_undetermined':len(results),'labels':dict(labels),
           'source_summary_and_manifest_hashes_checked':checked,'source_archives_modified':False,'native_inputs':0,'runs':results}
    out.mkdir(parents=True,exist_ok=True);(out/'index.json').write_text(json.dumps(index,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({k:v for k,v in index.items() if k!='runs'},ensure_ascii=False,indent=2))


if __name__=='__main__':main()
