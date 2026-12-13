from concurrent.futures import ThreadPoolExecutor
import itertools,json,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def run(case):
    variant,origin=case
    proc=subprocess.run([sys.executable,'-X','utf8','tools/rehearse_shards_shore_site.py',
        'WP6-S4-Shards-site.json',json.dumps(origin),variant],cwd=ROOT,check=True,capture_output=True,text=True,timeout=180)
    return json.loads(proc.stdout)
if __name__=='__main__':
    for variant in ('nominal','high','clamped'):
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows=list(pool.map(run,((variant,o) for o in itertools.product((-.05,0,.05),(-.05,0,.05),(-1,0,1)))))
        (ROOT/'output/wp-reports'/('WP6-S4-'+variant+'-27.json')).write_text(json.dumps(rows,indent=2))
        print(variant,sum(bool(r.get('stopped')) and r.get('terminal')=='observed_departure_and_handoff' and not r.get('failure') for r in rows),len(rows),flush=True)
