"""Re-evaluate recorded observations, checking the issued decisions and receipts.

No launcher, live observer or input calls. An instrumented pass is replayed
only on the observations actually consumed by the original process.
"""
import argparse
from collections import Counter
from dataclasses import asdict
import json
import math
from pathlib import Path
from time import perf_counter

import numpy as np

from .clearance import Scene
from .pass_controller import StarboardPass
from .review import inputs
from .strike import Budget
from .training import OUT, plan_id, read
from .training_input import TrainingSession

HOLDOUTS = (('marceau-shimakaze-h', 35.5, .67, True),
            ('marceau-kleber-i', 191.6, .79, False),
            ('marceau-libertad-j', 26., .95, True))


def check(tag, axis, right, pursuit, archive):
    trace = inputs(plan_id(tag))
    session = TrainingSession(read(OUT / (tag + '.json')))
    driver = StarboardPass(axis, right=right, pursuit=pursuit, automatic_slot=True,
                           scene=Scene((), ()), budget=Budget(trigger=.13, time_error=.025))
    changes, actions = Counter(), Counter()
    steps, costs, ages = 0, [], []
    with (archive / (tag + '.jsonl')).open('rb') as f:
        for raw in f:
            row = json.loads(raw)
            seq = row['seq']
            if seq not in trace:
                continue
            tick = trace[seq]
            begin = perf_counter()
            sample = session.read(row)
            order = driver.step(sample, narrow_verified=True)
            elapsed = (perf_counter() - begin) * 1000
            for name, value in asdict(order).items():
                original = tick['order'][name]
                if (isinstance(value, float) and isinstance(original, float)
                    and math.isclose(value, original, rel_tol=1.e-7, abs_tol=1.e-6)):
                    continue
                if value != original:
                    changes[name] += 1
            if '3' in tick['actions']:
                driver.switched(row['time'])
                actions['switch'] += 1
            if 'press' in tick['actions']:
                driver.sent(sample)
                actions['release'] += 1
            if order.phase not in ('exit', 'wait', 'hold'):
                costs.append(elapsed)
                ages.append(tick['age'] * 1000.)
            steps += 1
    if (not steps or steps != len(trace) or len(driver.used) != 2
            or actions != Counter(switch=1, release=2) or driver.stopped != 'both_reloads'):
        raise ValueError('incomplete pass or receipt sequence')

    def summary(values):
        return dict(zip(('median', 'p90', 'p99', 'max'),
                        np.round(np.percentile(values, [50, 90, 99, 100]), 4).tolist()))

    return dict(steps=steps, changes=dict(changes), actions=dict(actions),
                measurement_n=len(costs), calc_ms=summary(costs), live_read_age_ms=summary(ages))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, default=OUT / 'holdout')
    args = parser.parse_args()
    stats = {tag: check(tag, axis, right, pursuit, args.archive)
             for tag, axis, right, pursuit in HOLDOUTS}
    (OUT / 'duel-check.json').write_text(json.dumps(stats, indent=2) + '\n', encoding='utf8')
    for name, report in stats.items():
        print(name, report['steps'], report['changes'], report['calc_ms'])
    if any(r['changes'] for r in stats.values()):
        raise SystemExit(1)
