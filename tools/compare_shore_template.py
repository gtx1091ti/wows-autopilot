"""Compare approved shoreline firmware and current code using simulated actuators only."""
import hashlib
import itertools
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

ROOT=Path(__file__).resolve().parents[1]
PLAN=ROOT/'output/wp-plans/WP6-first-shore/plan.json'
REPORT=ROOT/'output/wp-reports/WP6-shore-template-equivalence.json'
SAMPLE="""
import json,sys
from tools.rehearse_formal_shore import rehearse
r=rehearse(*json.loads(sys.argv[1]))
print(json.dumps({k:r[k] for k in ('origin','terminal','stopped','failure','inputs','contact','departure','handoff','guard_denials')}))
"""


def measure(root,origin):
    p=subprocess.run([sys.executable,'-X','utf8','-c',SAMPLE,json.dumps(origin)],cwd=root,
                     capture_output=True,text=True,encoding='utf8',timeout=180)
    if p.returncode:raise RuntimeError(p.stderr[-2400:])
    return json.loads(p.stdout.strip().splitlines()[-1])


def compare(base,origin):
    old=measure(base,origin)
    current=measure(ROOT,origin)
    fields=('terminal','stopped','failure','inputs','departure','handoff','guard_denials','contact')
    return dict(origin=origin,changed=[k for k in fields if old[k]!=current[k]],old=old,current=current)


def main():
    plan=json.loads(PLAN.read_bytes())
    snap=ROOT/'evidence/telemetry/trials'/plan['capture_id']/'source-snapshot'
    origins=list(itertools.product((-.05,0,.05),(-.05,0,.05),(-1,0,1)))
    with tempfile.TemporaryDirectory(prefix='wows-shore-archive-') as temp:
        base=Path(temp)
        for name,digest in plan['source_hashes'].items():
            source=snap/name
            if hashlib.sha256(source.read_bytes()).hexdigest()!=digest:raise ValueError(name)
            target=base/name
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(source,target)
        # The historical manifest omits transitive imports for unused camera
        # utilities. Seed missing modules only; report every one actually loaded.
        for package in ('tools','wows_autopilot'):
            for source in (ROOT/package).glob('*.py'):
                target=base/package/source.name
                if not target.exists():shutil.copyfile(source,target)
        seed=Path('evidence/telemetry/trials/island-host-smoke-20261207T003815Z')
        for name in ('assets/maps/13699633/visualization-ui-bindings.json','output/map-catalog.json',
                     'output/tactical-ship-catalog.json','output/live-expanded-ship-catalog.json',
                     'assets/parameters/13699633/ship-index.json'):
            if not (base/name).exists():shutil.copyfile(ROOT/name,base/name)
        (base/seed).mkdir(parents=True)
        for name in ('probe-journal-full.jsonl','actual-map.json'):
            shutil.copyfile(ROOT/seed/name,base/seed/name)
        rows=[]
        with ThreadPoolExecutor(max_workers=3) as pool:
            for row in pool.map(lambda origin:compare(base,origin),origins):
                rows.append(row)
                print(row['origin'],row['changed'],flush=True)
        REPORT.write_text(json.dumps(rows,indent=2))
        if any(r['changed'] or not r['current']['stopped'] or r['current']['failure'] for r in rows):
            raise SystemExit('Equivalence needs review')
if __name__=='__main__':main()
