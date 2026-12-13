"""WP2c audit using archived controls and real recovery logic; no native input."""
import json, sys
from pathlib import Path
from collections import Counter
from itertools import pairwise
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tests.test_stop_recovery import StopRecoveryTests
from wows_autopilot.control_rollout import Controls

trials=ROOT/'evidence/telemetry/trials'
current='director-training-20261206T233824Z'

def live(name):
    folder=trials/name
    receipts=[]
    invalid=Counter()
    seqs=[]
    gaps=0
    for line in (folder/'director-training.jsonl').open(encoding='utf8'):
        e=json.loads(line)
        if e['kind']=='scoped_input' and e['receipt']['kind']=='navigation_key' and e['receipt']['input_inserted']:
            receipts.append(e['receipt'])
        if e['kind']=='navigation_invalidated_main_release':
            invalid[str(e['had_final_solution'])]+=1
        if e['kind']=='tactical_decision':
            seqs.append(e['source_frame'])
        gaps+=e['kind']=='main_order_gap'
    clocks={}
    with (folder/'director-frames.jsonl').open(encoding='utf8') as stream:
        for line in stream:
            row=json.loads(line);clocks[row['sequence']]=row['game_clock']
    duration=120. if name==current else clocks[max(seqs)]-clocks[min(seqs)]
    keys=Counter(r['key'] for r in receipts)
    return dict(capture=name,seconds=duration,keys=keys,invalidations=invalid,order_gaps=gaps,
                inputs_per_min=len(receipts)*60/duration,rudder_per_min=(keys['q']+keys['e'])*60/duration,
                invalidations_per_min=sum(invalid.values())*60/duration)

def compare(path):
    rows=json.loads(path.read_text(encoding='utf8'))['rows']
    seconds=rows[-1]['game_clock']-rows[0]['game_clock']
    result={}
    for mode in ('before','after'):
        cuts=Counter()
        for a,b in pairwise(rows):
            ac=a[mode]['control'];bc=b[mode]['control']
            cuts['either']+=ac!=bc
            cuts['rudder']+=ac['rudder']!=bc['rudder']
            cuts['telegraph']+=ac['telegraph']!=bc['telegraph']
        result[mode]=dict(counts=cuts,per_min={k:v*60/seconds for k,v in cuts.items()})
    return dict(capture=path.stem,seconds=seconds,**result)

def replay(with_handoff):
    f=trials/current
    raw=[json.loads(l) for l in (f/'probe-journal-full.jsonl').open(encoding='utf8')]
    rows=[r for r in raw if 239<=r['sequence']<=246]
    test=StopRecoveryTests()
    pending=('rudder',Controls(-1,2),238,49.986) if with_handoff else None
    fx=test.fixture(telegraph=-1,rudder=1)
    # Set up recovery with the real sequence number and capture-relative clocks.
    for row in rows:
        elapsed=row['game_clock']-rows[0]['game_clock']
        gear,rudder=[r['data'] for r in row['components']['global']['cruise'][:2]]
        test.sample(fx,row['sequence'],elapsed,gear['state'],rudder['state'],gear['value'],rudder['value'])
        if row is rows[0]:
            fx.recovery=type(fx.recovery).from_observation(fx.world,fx.frame,authorized=True,
                now_game=100.,now_monotonic=50.,clock=lambda:fx.clock.now,stop_requested=lambda:False,pending_command=pending)
        result=test.step(fx)
    return dict(receipts=result['input_receipts'],ack=result['ack_events'],stopped=result['stopped_observed'])

if __name__=='__main__':
    paths=sorted((ROOT/'output/wp-reports/WP2-attribution').glob('asym*.json'))
    results=dict(real=[live(p.stem) for p in paths]+[live(current)],paired=[compare(p) for p in paths],
                 recovery_only=replay(False),with_inflight=replay(True))
    (ROOT/'output/wp-reports/WP2c-audit.json').write_text(json.dumps(results,indent=2))
    for r in results['real']:print(r['capture'],r['seconds'],r['inputs_per_min'],r['rudder_per_min'],r['invalidations_per_min'],r['invalidations'])
    for r in results['paired']:print(r['capture'],r['before']['per_min'],r['after']['per_min'])
    for k in ('recovery_only','with_inflight'):print(k,[(v['source_sequence'],v['key']) for v in results[k]['receipts']],results[k]['ack'])
