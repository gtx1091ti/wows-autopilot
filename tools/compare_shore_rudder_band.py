"""Offline A/B of a hold-current-helm tie band among already validated escape candidates."""
from concurrent.futures import ThreadPoolExecutor
import itertools
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.rehearse_tierra_shore_site import fixture,run_one
from wows_autopilot.shore_escape import ShoreEscape
from wows_autopilot.control_rollout import Controls


def experiment(site,origin,band_m):
    choose=ShoreEscape.choose
    io=fixture.SimulatedInput()
    held=0
    def with_band(self,clock,current,validate):
        nonlocal held
        desired,receipt=choose(self,clock,current,validate)
        eligible={r['rudder']:r for r in receipt['trials'] if r['gear']==desired.telegraph and r['allowed']}
        if current.rudder!=desired.rudder and current.rudder in eligible and desired.rudder in eligible:
            gain=eligible[desired.rudder]['terminal_tip_gain_km']-eligible[current.rudder]['terminal_tip_gain_km']
            if gain*1000<=band_m:
                desired=Controls(desired.telegraph,current.rudder)
                held+=1
        return desired,receipt
    try:
        with patch.object(fixture,'SimulatedInput',lambda:io),patch.object(ShoreEscape,'choose',with_band):
            r=run_one(site,origin)
        return dict(origin=origin,held=held,terminal=r['terminal'],stopped=r['stopped'],failure=r['failure'],
                    handoff_s=(r['handoff'] or {}).get('elapsed_since_contact_s'),inputs=io.keys)
    except ValueError as error:
        return dict(origin=origin,held=held,failure=str(error),inputs=io.keys)


if __name__=='__main__':
    site,band=sys.argv[1:3]
    if len(sys.argv)>3:
        print(json.dumps(experiment(site,json.loads(sys.argv[3]),float(band))))
    else:
        def run(origin):
            p=subprocess.run([sys.executable,__file__,site,band,json.dumps(origin)],capture_output=True,text=True,check=True)
            return json.loads(p.stdout)
        with ThreadPoolExecutor(max_workers=3) as pool:
            rows=list(pool.map(run,itertools.product((-.05,0,.05),(-.05,0,.05),(-1,0,1))))
        out=ROOT/'output/wp-reports'/(Path(site).stem+'-rudder-band-'+band+'.json')
        out.write_text(json.dumps(rows,indent=2))
        print(len(rows),sum(r.get('stopped',False) and not r['failure'] for r in rows),max(len(r['inputs']) for r in rows))
