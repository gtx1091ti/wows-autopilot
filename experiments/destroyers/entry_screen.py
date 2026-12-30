"""Rank open-water entry programs offline, with observations refreshed before release.

Each accepted instant is a feasible *first* issue for the entire pair. The
camera solution and second issue time may adapt to fresh observations. A
common interval across alternatives is not permission to fire blindly.
"""
from dataclasses import dataclass, asdict
import argparse
import json
from pathlib import Path

from .approach_review import DT, approach, compare
from .knife_assay import CONTACTS, anchors


@dataclass(frozen=True)
class Entry:
    start_s: float
    hold_s: float
    windows: tuple
    clearance_m: float | None
    rejection: str | None

    @property
    def longest(self):
        return max(self.windows,key=lambda q:q[1]-q[0],default=None)


def programs(obs):
    """Include straight ahead and one starboard half-detent followed by neutral."""
    half = .5 / obs.model.parameters.rudder_rate_per_second
    holds = sorted({round(half*units/(3*DT))*DT for units in range(3,11)})
    return (0.,*holds)


def intersection(reviews):
    if not reviews:
        raise ValueError('missing scenarios')
    shared = None
    for row in reviews:
        if row['status'] != 'scanned':
            return ()
        times = {i for t0,t1 in row['windows'] for i in range(round(t0/DT),round(t1/DT)+1)}
        shared = times if shared is None else shared & times
    intervals = []
    for tick in sorted(shared):
        if intervals and tick==intervals[-1][1]+1:
            intervals[-1][1] = tick
        else:
            intervals.append([tick,tick])
    return tuple((round(start*DT,3),round(end*DT,3)) for start,end in intervals)


def evaluate(obs, target, hold, *, start=1., extra_s=.02, variation_s=.16, bearing_delta=0.):
    if not 0 <= variation_s < 1 or (hold and hold <= variation_s):
        raise ValueError('invalid command uncertainty')
    durations = (hold-variation_s,hold,hold+variation_s) if hold else (0.,)
    trials = []
    for duration in durations:
        for expiry in (None,2.):
            path = approach(obs,start,duration,expiry=expiry)
            trial = compare(obs.ship,path,target,error_s=extra_s,course_change=bearing_delta)
            if trial['status'] != 'scanned':
                return Entry(start,hold,(),None,trial['status'])
            trials.append(trial)
            if not intersection(trials):
                return Entry(start,hold,(),None,'no_shared_window')
    clearance = min(t['sampled_clearance_m'] for t in trials)
    return Entry(start,hold,intersection(trials),clearance,None)


def select(results):
    def rank(plan):
        start, end = plan.longest
        return round(end-start,3), plan.clearance_m, -plan.hold_s
    return max((q for q in results if q.windows and q.rejection is None),key=rank,default=None)


def screen(obs, target, **stress):
    options = [evaluate(obs,target,t,**stress) for t in programs(obs)]
    winner = select(options)
    return dict(choice=asdict(winner) if winner else None, options=list(map(asdict, options)))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--samples',type=Path,required=True)
    cli.add_argument('--out',type=Path,required=True)
    args = cli.parse_args()
    reports = {}
    for key, i, state in anchors(args.samples):
        outcomes = {}
        for case in CONTACTS:
            record = screen(state,case)
            outcomes[case[0]] = record
            print(key,case[0],record['choice'],flush=True)
        reports[key] = dict(index=i,scenes=outcomes)
    if not reports:
        raise ValueError('no recorded start states')
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(dict(offline_only=True, measured_launch=False, records=reports),
                                   indent=2,allow_nan=False)+'\n',encoding='utf8')
