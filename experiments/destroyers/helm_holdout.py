"""Independent half-rudder trial, using only the issued program at each start."""
import argparse
import json
from pathlib import Path

from .helm_render_review import fix, interpolate
from .helm_tracker import Tracker
from .motion import Change, Course, centre, difference
from .profiles import profile
from .training import OUT, read
from .training_input import TrainingSession

HOLDOUT = 'marceau-holdout-l'
HORIZONS = (1., 2.8, 4.05, 4.7, 5.65, 7., 9.)


def evaluate(phase, raw):
    events = [json.loads(line) for line in (OUT/(HOLDOUT+'-'+phase+'.jsonl')).read_bytes().splitlines()]
    if (events[0]['kind']!='initial' or events[-1]['kind']!='stopped' or
            events[-1]['counts'] != [8,10]):
        raise ValueError('not an independently completed trial')
    plan = read(OUT/(HOLDOUT+'.json'))
    first = next(r for r in events if r.get('counts') == [4,1])
    second = next(r for r in events if r.get('counts') == [4,3])
    checkpoints = {first['seq']:1,second['seq']:-1}
    session, tracker = TrainingSession(plan), Tracker()
    mounts = profile(plan['own']).tubes.mounts
    time0 = events[0]['t']
    tape, paths, transitions, updates = [], {}, [], {}
    with raw.open('rb') as src:
        for data in src:
            if not data.endswith(b'\n'):
                break
            r = json.loads(data)
            rel = r['time']-time0
            if rel < -2:
                continue
            if rel > 78:
                break
            if r['run'] != HOLDOUT or r['session'] != plan['session'] or not r['active']:
                raise ValueError('mixed recording')
            if tape and r['time'] <= tape[-1].time:
                continue
            row = fix(r,mounts)
            tape.append(row)
            if r['time'] > time0 + 53.5:
                continue
            sample = session.read(r)
            estimate = tracker.read(sample)
            if sample.control.rudder != (transitions[-1][1] if transitions else 0):
                transitions.append((rel,sample.control.rudder))
            # The proposed release instant is fixed at 4.05 s after helm-on.
            # Independently refresh once, near the start of its last .30 s.
            for direction,(start,*_) in paths.items():
                eta = start + 4.05 - r['time']
                if direction not in updates and .20 <= eta <= .30 and estimate is not None:
                    baseline = Course(sample.model,sample.self_state,sample.control,eta).at(eta)
                    updates[direction] = (eta, estimate.course(eta).at(eta), baseline)
            if r['seq'] not in checkpoints:
                continue
            side = checkpoints[r['seq']]
            if (not estimate or sample.control.rudder or sample.control.telegraph!=4
                    or estimate.pending or abs(estimate.initial.rudder_fraction)>.01):
                raise ValueError('invalid program anchor')
            orders = (Change(0.,rudder=side),Change(2.8,rudder=0))
            old = Course(sample.model,sample.self_state,sample.control,9.,orders)
            revised = estimate.course(9.,orders)
            paths[side] = (r['time'],row,old,revised,estimate.phase_s)
    if set(paths) != {1,-1}:
        raise ValueError('missing program input')
    result = {}
    stamps = [f.time for f in tape]
    for side, (start,pose,old,rev,delay) in paths.items():
        points = {}
        for dt in HORIZONS:
            goal = interpolate(tape,stamps,start+dt)
            if goal is None:
                raise ValueError('missing ground truth')
            q, q1 = old.at(dt),rev.at(dt)
            points[str(dt)] = dict(observed_turn=difference(goal.heading,pose.heading),
                old_turn=difference(q.heading_deg,pose.heading),
                turn=difference(q1.heading_deg,pose.heading),
                old_error_m=1000*(centre(q)-goal.pos).norm(),error_m=1000*(centre(q1)-goal.pos).norm(),
                old_error_deg=difference(q.heading_deg,goal.heading),
                error_deg=difference(q1.heading_deg,goal.heading))
        gap, short, baseline = updates[side]
        target = interpolate(tape,stamps,start+4.05)
        updated = dict(lead_s=gap,old_error_m=1000*(centre(baseline)-target.pos).norm(),
                       old_error_deg=difference(baseline.heading_deg,target.heading),
                       error_m=1000*(centre(short)-target.pos).norm(),
                       error_deg=difference(short.heading_deg,target.heading))
        result['right' if side==1 else 'left'] = dict(points=points,prior_s=delay,
                                                       refreshed=updated,speed_kn=rev.at(0.).speed_knots)
    return dict(orders=transitions, counts=events[-1]['counts'], stop_s=events[-1]['t'], trials=result)


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--archive', type=Path,default=OUT.parent/'motion2'/'holdout-l'/'raw')
    cli.add_argument('--out', type=Path,default=OUT.parent/'motion2'/'independent.json')
    args = cli.parse_args()
    results = {phase:evaluate(phase,args.archive/(HOLDOUT+'.jsonl')) for phase in ('boost','ordinary')}
    for phase,data in results.items():
        for label,r in data['trials'].items():
            print(phase,label,'4.05 s',r['points']['4.05'])
    args.out.parent.mkdir(parents=True,exist_ok=True)
    args.out.write_text(json.dumps(results,indent=2,allow_nan=False)+'\n',encoding='utf8')
