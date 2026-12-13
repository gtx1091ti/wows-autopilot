from concurrent.futures import ThreadPoolExecutor
import hashlib,itertools,json,subprocess,sys
from pathlib import Path
root=Path(__file__).resolve().parents[1]
runner=Path(__file__).with_name('rehearse_formal_terminal.py')
out=root/'output/wp-reports/terminal-grid-mainline'
out.mkdir(exist_ok=True)
def fingerprint():
    stage=Path(__file__).resolve().parents[1]
    digest=hashlib.sha256()
    for p in sorted([*stage.glob('wows_autopilot/*.py'),*stage.glob('wows_autopilot/*.js'),
                     *stage.glob('tools/*.cjs'),runner]):
        digest.update(p.name.encode()+b'\0'+p.read_bytes())
    return digest.hexdigest()
BUILD=fingerprint()
def run(case):
    origin,delay,stretch=case
    name='_'.join(str(v) for v in (*origin,delay,stretch))
    target=out/(name+'.json')
    if target.exists():
        saved=json.loads(target.read_bytes())
        if saved.get('tested_build')==BUILD:return name,saved['reason'],saved['min_distance_m']
    proc=subprocess.run([sys.executable,'-X','utf8',str(runner),json.dumps(origin),
                         str(delay),str(stretch),str(target)],cwd=root,check=True,capture_output=True,text=True,timeout=240)
    result=json.loads(target.read_bytes());rows=result.pop('rows');result['last']=rows[-1] if rows else None
    result['tested_build']=BUILD
    result['pulses']=len(result.pop('inputs'))
    result['rejected']=[r for r in rows if r['terminal_check'] not in (None,'clear')]
    result['min_distance_m']=1000*min(r['target_distance'] for r in rows) if rows else None
    target.write_text(json.dumps(result))
    return name,result['reason'],result['min_distance_m']
if __name__=='__main__':
    cases=list(itertools.product(itertools.product((-.05,0,.05),(-.05,0,.05),(-1,0,1)),(.5,2.),(1.,1.04)))
    if '--probe' in sys.argv:cases=[((0,0,0),2.,1.04),((-.05,-.05,-1),.5,1.),((.05,.05,1),2.,1.)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        for row in pool.map(run,cases):print(row,flush=True)
