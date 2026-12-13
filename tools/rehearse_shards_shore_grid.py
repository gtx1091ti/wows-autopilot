from concurrent.futures import ThreadPoolExecutor
import itertools,json,subprocess,sys
from tools.rehearse_shards_shore_site import ROOT
def run(args):
    site,origin=args
    p=subprocess.run([sys.executable,'-X','utf8','tools/rehearse_shards_shore_site.py',site,json.dumps(origin)],
                     check=True,capture_output=True,text=True,cwd=ROOT,timeout=180)
    return json.loads(p.stdout)
if __name__=='__main__':
    for site in sys.argv[1:]:
        with ThreadPoolExecutor(max_workers=3) as pool:
            rows=list(pool.map(run,((site,o) for o in itertools.product((-.05,0,.05),(-.05,0,.05),(-1,0,1)))))
        (ROOT/'output/wp-reports'/site.replace('-site.json','-27.json')).write_text(json.dumps(rows,indent=2))
        print(site,sum(x.get('stopped',False) and x['terminal']=='observed_departure_and_handoff' for x in rows),len(rows),flush=True)
