"""Offline causal observer timing ablation. Run as python -m tools.audit_motion_timing.

Only acknowledged, single-step inputs can alter historical observer state.
Future controls are identical across variants. Receipt clocks are insertion
times, not measurements of when the simulation actually applied each key.
"""
import json
from collections import defaultdict
from dataclasses import replace
from math import hypot
from unittest.mock import patch

import numpy as np
from tools import compare_navigation_anchors as replay
from tools.verify_marker_step import ROOT, CASES, intervals, load_shared_motion

TRIALS = ['20261212T' + t + 'Z' for t in (
    '185942143888', '183111065566', '180635973961', '102601236858', '100137888197'
)] + CASES
MODES = ('observed', 'telegraph', 'rudder', 'both', 'midpoint')
POWER_MODES = ('observed', 'forecast_power')
HOLDOUT = ['20261210T' + t + 'Z' for t in (
    '102804821409', '104429924159', '105605933765', '111043995591',
    '112035895607', '113634127826', '115012178046'
)] + ['20261212T174110298283Z']


def advance(model, state, controls, duration):
    while duration > 1e-9:
        dt = min(.25, duration)
        state = model.advance(state, controls, dt)
        duration -= dt
    return state


def split_history(start, end, old, current, events, mode):
    if not events or not intervals(start, end, old, current, events):
        return None
    selected = []
    for stamp, key in events:
        axis = 'telegraph' if key in ('w', 's') else 'rudder'
        if mode in ('both', 'midpoint', axis):
            selected.append(((stamp + end)/2 if mode == 'midpoint' else stamp, key))
    if not selected:
        return None
    expected = replace(old, **{
        axis: getattr(current, axis) for axis in ('telegraph', 'rudder')
        if mode in ('both', 'midpoint', axis)
    })
    return intervals(start, end, old, expected, selected)


def trial(folder, model, modes=MODES):
    keys = defaultdict(list)
    with (folder/'director-training.jsonl').open('rb') as stream:
        for event in map(json.loads, stream):
            r = event.get('receipt') or {}
            if (event.get('kind') == 'scoped_input' and r.get('kind') == 'navigation_key'
                    and r.get('input_inserted')):
                keys[r['observed_sequence']].append((r['now_game'], r['key']))

    class Original(replay.MotionObserver):
        def _forecast_power(self, model, anchor, world, state, controls):
            return state

    class ParallelObserver(Original):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.others = {mode: (replay_base if mode == 'forecast_power' else Original)(
                *args, **kwargs) for mode in modes[1:]}
            self.last = None

        def sample(self, world):
            base = super().sample(world)
            states = [base.state]
            for mode, observer in self.others.items():
                if (mode != 'forecast_power' and observer.previous and self.last + 1 == world.sequence and
                        observer.context == self.context):
                    t, state, old = observer.previous
                    parts = split_history(t, world.game_clock, old, base.controls, keys[self.last], mode)
                    if parts:
                        for dt, control in parts[:-1]:
                            state = advance(model, state, control, dt)
                        dt, control = parts[-1]
                        observer.previous = (world.game_clock - dt, state, control)
                states.append(observer.sample(world).state)
            self.last = world.sequence
            estimates[world.sequence] = states
            return base

    estimates = {}
    replay_base = replay.MotionObserver
    with patch.object(replay, 'MotionObserver', ParallelObserver):
        records = replay.load(folder, model, motion_samples={})
    for i in range(4, len(records)-2, 2):
        t, seq, state, _, _, _ = records[i]
        if state.obstructed or state.speed_knots < 1 or t-records[i-1][0] > .8:
            continue
        variants = estimates[seq]
        changes = 0
        for j in range(i+1, min(i+11, len(records))):
            start, k, _, before, _, _ = records[j-1]
            end, n, observed, current, (x, z), _ = records[j]
            parts = intervals(start, end, before, current, keys[k])
            if not parts or n != k+1 or observed.obstructed:
                break
            changes += int(bool(keys[k]))
            for dt, order in parts:
                variants = [advance(model, v, order, dt) for v in variants]
            if j-i in (2, 10) and abs(end-t-.5*(j-i)) <= .25:
                yield (seq, (j-i)//2, changes,
                       [1000*hypot(v.x-x, v.north-z) for v in variants])


def summarize(rows, modes=MODES):
    return {f'{h}s_{group}': {'n': len(errors), 'p50_p95_m': dict(zip(
            modes, np.percentile(errors, [50, 95], axis=0).T.round(3).tolist()))}
            for h in (1, 5) for group in ('all', 'multiple')
            if (errors := [e for _, horizon, count, e in rows
                           if horizon == h and (group == 'all' or count >= 2)])}


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--power', action='store_true')
    power = parser.parse_args().power
    modes = POWER_MODES if power else MODES
    motion, _ = load_shared_motion(ROOT, candidate_path='output/controlled-motion-candidate-v9.json')
    combined, report, groups = [], {}, {}
    for label, names in [('original', TRIALS)] + ([('holdout', HOLDOUT)] if power else []):
        group = []
        for name in names:
            rows = list(trial(ROOT/'evidence/telemetry/trials'/('asymmetric-battle-'+name), motion, modes))
            group.extend(rows)
            report[name] = summarize(rows, modes)
        groups[label] = summarize(group, modes)
        combined.extend(group)
    print(json.dumps({'combined': summarize(combined, modes), 'groups': groups, 'trials': report}, indent=2))
