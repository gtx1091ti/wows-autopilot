"""Replay observed control states without resetting predictions mid-trial."""
import argparse,json,sys
from pathlib import Path
from math import hypot,sqrt
from dataclasses import asdict
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionState,MotionParameters,Controls,step

parser=argparse.ArgumentParser();parser.add_argument('report',type=Path)
parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
data=json.loads(args.report.read_text());rows=data['rows']
if len(rows)<2:raise ValueError('at least two observations required')
params=MotionParameters(**data.get('parameters',json.loads((ROOT/'output/motion-response-fit.json').read_text())['parameters']))
state=MotionState(**rows[0]['actual']);samples=[]
for before,after in zip(rows,rows[1:]):
    elapsed=after['game_clock']-before['game_clock']
    if not 0<elapsed<2:raise ValueError('invalid observation interval')
    # Observed control changes are applied at the first confirming frame.
    # Input-to-frame latency remains part of the measured model error.
    control=Controls(**before['current'])
    while elapsed>1e-9:
        dt=min(.25,elapsed);state=step(state,control,params,dt);elapsed-=dt
    actual=after['actual']
    samples.append({'elapsed_seconds':after['game_clock']-rows[0]['game_clock'],
                    'position_error_m':hypot(state.x-actual['x'],state.north-actual['north'])*1000,
                    'heading_error_degrees':abs((state.heading_deg-actual['heading_deg']+180)%360-180),
                    'predicted':asdict(state)})
result={'source':str(args.report),'samples':len(samples),'duration_seconds':samples[-1]['elapsed_seconds'],
        'position_rmse_m':sqrt(sum(s['position_error_m']**2 for s in samples)/len(samples)),
        'position_max_m':max(s['position_error_m'] for s in samples),
        'heading_max_degrees':max(s['heading_error_degrees'] for s in samples),
        'heading_change_degrees':(rows[-1]['actual']['heading_deg']-rows[0]['actual']['heading_deg']+180)%360-180,
        'inputs':[{'sequence':s['sequence'],'key':s['key_sent']} for s in rows if s['key_sent']],
        'endpoint':samples[-1],'trial_failure':data['failure'],
        'scope':'single trial; actual control replay, no prediction state resets; no combat validation',
        'samples_detail':samples}
args.output.write_text(json.dumps(result,indent=2))
print(json.dumps({k:v for k,v in result.items() if k!='samples_detail'},indent=2))
