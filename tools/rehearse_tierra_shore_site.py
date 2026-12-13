"""Use the existing Tierra closed-loop fixture with a different frozen shoreline site."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import itertools
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools import rehearse_formal_shore as fixture
from tools.run_shore_measurement import ShoreMeasurement


def run_one(site,origin):
    # All shoreline decisions, gates, and input scheduling remain in the host.
    def construct(plan,*args,**kwargs):
        return ShoreMeasurement(dict(plan,site_file=site),*args,**kwargs)
    with patch.object(fixture,'ShoreMeasurement',construct):
        return fixture.rehearse(*origin)


def child(site,origin):
    proc=subprocess.run([sys.executable,'-X','utf8',__file__,site,'--origin',*map(str,origin)],cwd=ROOT,
                        capture_output=True,text=True,encoding='utf8',timeout=240)
    if proc.returncode:
        return dict(origin=origin,error=proc.stderr[-1200:])
    r=json.loads(proc.stdout)
    return {k:r[k] for k in ('origin','terminal','stopped','failure','inputs','contact','departure','handoff','guard_denials')}


if __name__=='__main__':
    args=argparse.ArgumentParser()
    args.add_argument('site')
    args.add_argument('--origin',nargs=3,type=float)
    args.add_argument('--output',type=Path)
    a=args.parse_args()
    if a.origin:
        print(json.dumps(run_one(a.site,a.origin)))
    else:
        if not a.output:args.error('--output required for the grid')
        origins=list(itertools.product((-.05,0,.05),(-.05,0,.05),(-1,0,1)))
        with ThreadPoolExecutor(max_workers=3) as pool:
            results=list(pool.map(lambda o:child(a.site,o),origins))
        a.output.write_text(json.dumps(results,indent=2))
        bad=[r for r in results if r.get('error') or not r['stopped'] or r['failure'] or r['terminal']!='observed_departure_and_handoff']
        print(len(results),len(bad))
        if bad:print(bad[0].get('error') or bad[0]['terminal']);sys.exit(1)
