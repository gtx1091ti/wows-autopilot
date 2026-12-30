"""Shadow only the decision at actual release instants. No alternate command replay."""
import argparse
from copy import copy
from dataclasses import asdict
import json
from pathlib import Path

from .check_duel import HOLDOUTS
from .clearance import Scene
from .helm_render_review import shot_sample
from .helm_tracker import Tracker
from .pass_controller import StarboardPass
from .review import inputs
from .strike import Budget
from .training import OUT, read
from .training_input import TrainingSession


def review(tag, axis, right, pursuit, archive):
    trace = inputs(tag)
    presses = [i for i,r in trace.items() if 'press' in r['actions']]
    session = TrainingSession(read(OUT/(tag+'.json')))
    driver = StarboardPass(axis, right=right, pursuit=pursuit, automatic_slot=True,
                           scene=Scene((), ()), budget=Budget(trigger=.13,time_error=.025))
    tracker = Tracker()
    result = []
    with (archive/(tag+'.jsonl')).open('rb') as stream:
        for line in stream:
            r = json.loads(line)
            seq = r['seq']
            if seq > presses[-1]:
                break
            if seq not in trace:
                continue
            tick = trace[seq]
            sample = session.read(r)
            forecast = tracker.read(sample)
            if seq in presses:
                # Fork before feedback, including the first rack's actual ACK.
                shadow = copy(driver)
                shadow.used = driver.used.copy()
                shadow.shots = driver.shots.copy()
                sync = shot_sample(sample, forecast)
                alternate = shadow.step(sync, narrow_verified=True)
            observed = driver.step(sample, narrow_verified=True)
            if '3' in tick['actions']:
                driver.switched(r['time'])
            if seq in presses:
                if not observed.click:
                    raise ValueError('original press not reproduced')
                result.append(dict(seq=seq, original=asdict(observed), alternative=asdict(alternate),
                                   used=sorted(shadow.used), delay=forecast.phase_s,
                                   hud_yaw=sample.self_state.yaw_rate_deg_s,
                                   deck_yaw=sync.self_state.yaw_rate_deg_s,
                                   actual_helm=sync.self_state.rudder_fraction,
                                   projected_helm=forecast.initial.rudder_fraction))
                driver.sent(sample)
    if len(result) != 2:
        raise ValueError('incomplete starboard pair')
    return result


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    args = parser.parse_args()
    records = {case[0]:review(*case,OUT/'holdout') for case in HOLDOUTS}
    args.out.parent.mkdir(parents=True,exist_ok=True)
    args.out.write_text(json.dumps(records,indent=2,allow_nan=False)+'\n',encoding='utf8')
    for tag,pair in records.items():
        for p in pair:
            print(tag,p['seq'],p['alternative']['phase'],p['alternative']['reason'],
                  p['original']['reserve'],p['alternative']['reserve'])
