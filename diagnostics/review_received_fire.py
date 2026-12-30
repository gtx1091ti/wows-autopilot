"""Inspect the two independent receipt streams in one sealed sandbox replay.

Opening the archive never loads a battle controller. Keep vehicle-scoped round
IDs separate from the contact callback counter. Missing or late observations
are reported as such. A terminal point is not evidence of damage.
"""
from __future__ import annotations

import argparse
from bisect import bisect_left
from collections import Counter
import json
import math
from pathlib import Path
import statistics
import sys

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wows_autopilot.fire_ledger import TERMINAL_LAG_S, exposure_point
from wows_autopilot.sandbox_replay_codec import iter_frames


def _finite(n):
    return type(n) in (int, float) and math.isfinite(n)


def _distance_at(times, poses, when, point):
    i = bisect_left(times, when)
    if i < len(times) and times[i] == when:
        x, z = poses[i]
    elif not 0 < i < len(times) or times[i] - times[i-1] > 1.5:
        return None
    else:
        u = (when - times[i-1]) / (times[i] - times[i-1])
        x, z = (a + u * (b-a) for a, b in zip(poses[i-1], poses[i]))
    return math.hypot(x-point[0], z-point[2])


def _errors(estimate, point, when):
    if not estimate:
        return None
    x, _, z = estimate['point_m']
    return dict(horizontal_m=math.hypot(x-point[0], z-point[2]),
                time_s=estimate['clock']-when)


def _summary(values):
    ordered = sorted(abs(x) for x in values if _finite(x))
    if ordered:
        return dict(count=len(ordered), median=statistics.median(ordered),
                    p95=ordered[math.ceil(.95*len(ordered))-1], maximum=ordered[-1])
    return dict(count=0)


def review(frames, radius_m=1250):
    if not _finite(radius_m) or radius_m <= 0:
        raise ValueError('expected a positive review radius in map metres')
    capture = None
    clock, samples, names = {}, {}, {}
    rounds, resolved, ends, decisions = {}, {}, {}, {}
    contacts, losses = {}, {}
    final, status, drops = None, {}, Counter()
    for f in frames:
        key = f.get('capture_id')
        if not key or (capture is not None and key != capture):
            raise ValueError('missing or mixed capture identity')
        capture = key
        for s in (f.get('sandbox') or {}).get('ships', ()):
            if s.get('team') == 'enemy':
                names[str(s['id'])] = (s.get('name'), s.get('kind'))
        rec = f.get('received_fire') or {}
        if rec:
            status = {k: rec.get(k) for k in ('state', 'rejected', 'missing_sequences', 'dropped', 'truncated')}
            final = rec.get('summary') or final
        for r in rec.get('events', ()):
            if r.get('event') not in ('impact', 'damage'):
                continue
            ledger = contacts if r['event'] == 'impact' else losses
            uid = r['sequence'], r.get('item')
            if ledger.setdefault(uid, r) != r:
                raise ValueError('inconsistent receipt within capture')
        w = f.get('fire_watch') or {}
        for k in ('dropped_batches', 'dropped_events'):
            drops[k] = max(drops[k], w.get(k) or 0)
        if _finite(w.get('clock')) and w.get('source_frame') is not None and w.get('own_native_m'):
            stamp = w['clock']
            if clock.setdefault(w['source_frame'], stamp) != stamp:
                raise ValueError('contradictory replay clock')
            samples[stamp] = w['own_native_m']
        for e in w.get('events', ()):
            event = e.get('event')
            if event not in ('round', 'end', 'source_confirmed'):
                continue
            bank = {'round': rounds, 'source_confirmed': resolved, 'end': ends}[event]
            uid = e['vehicle'], e['sid'], e['clock'] if event == 'round' else e['spawn_clock']
            if bank.setdefault(uid, e) != e:
                raise ValueError('inconsistent projectile record within capture')
        source = (f.get('decision_source') or {}).get('sourceSequence')
        if source is None:
            continue
        plan = (f.get('frame_timing') or {}).get('planner') or {}
        delay = None
        costs = [plan.get(k) for k in ('copy_ms', 'queue_ms', 'planning_ms', 'poll_ms')]
        if plan.get('source_frame') == source and all(_finite(v) and v >= 0 for v in costs):
            delay = sum(costs)/1000
        for s in (f.get('salvo_observation') or {}).get('shells', ()):
            # Earlier recordings preserve only the firing group. Several
            # barrels can share it, so it cannot identify a projectile.
            if any(s.get(k) is None for k in ('source','shotId','ammo')):
                continue
            uid = str(s['source']), s['shotId'], s['ammo']
            decisions.setdefault(uid, (s.get('sourceVehicle'), source, f.get('source_frame'), delay))
    if not capture:
        raise ValueError('empty capture')
    times = sorted(samples)
    poses = [samples[t] for t in times]
    # A legacy proposal has no native vehicle ID. Require a unique
    # UI identity / projectile number / ammunition triple in this battle.
    def binding(k):
        r = resolved.get(k, rounds[k])
        return str(r.get('id') or ''), k[1], rounds[k]['ammo']
    counts = Counter(map(binding, rounds))
    checked = []
    for k, e in sorted(ends.items(), key=lambda item: item[1]['clock']):
        r = rounds.get(k)
        if not r:
            continue
        uid = binding(k)
        shooter = uid[0]
        name, kind = names.get(shooter, (None, None))
        first = decisions.get(uid)
        if counts[uid] != 1 or not shooter or (first and first[0] not in (None, k[0])):
            first = None
        when = e['clock']-TERMINAL_LAG_S
        def lead(seq):
            at = clock.get(seq)
            return when-at if at is not None and at >= k[2] else None
        _, source, observed, delay = first or (None, None, None, None)
        start = lead(source)
        estimate = r.get('prediction')
        ready = r.get('observed_age_s')
        if (r.get('terminal_on_arrival') or not _finite(ready) or ready < 0
                or k[2]+ready >= when):
            estimate = None
        # Freeze both branches from the first observation. Do not choose
        # the smaller error once the end position has become known.
        branch = exposure_point(estimate)
        point = e['point_m']
        checked.append(dict(vehicle=k[0], sid=k[1], spawn_clock=k[2], end_clock=e['clock'],
                            ui_id=shooter or None, name=name, kind=kind, ammo=r['ammo'],
                            role=resolved.get(k,r).get('role'), terminal=point,
                            own_distance_m=_distance_at(times,poses,when,point),
                            forecast_kind=estimate.get('kind') if estimate else None,
                            first_observation_s=when-k[2]-ready if estimate else None,
                            forecast_error=_errors(estimate,point,when),
                            used_alternate=branch is not estimate,
                            exposure_error=_errors(branch,point,when),
                            decision_source=source, observed_frame=observed,
                            observed_frame_lead_s=lead(observed), source_lead_s=start,
                            planner_s=delay, after_planner_s=start-delay
                            if start is not None and delay is not None else None))
    near = [x for x in checked if x['kind']=='Battleship' and x['role']=='main'
            and x['own_distance_m'] is not None and x['own_distance_m'] < radius_m]
    stats = {kind: {axis:_summary(x[kind][axis] for x in near if x[kind])
                    for axis in ('horizontal_m','time_s')}
             for kind in ('forecast_error','exposure_error')}
    for field in ('first_observation_s','source_lead_s','observed_frame_lead_s','after_planner_s'):
        lead_times = [x[field] for x in near if x[field] is not None]
        stats[field] = dict(measured=len(lead_times),positive=sum(t>0 for t in lead_times),
                            median=statistics.median(lead_times) if lead_times else None)
    mismatches = [key for key, count in [('contacts',len(contacts)),('damage_items',len(losses))]
                  if final is not None and final.get(key)!=count]
    return dict(capture=capture, radius_m=radius_m, terminal_lag_s=TERMINAL_LAG_S,
                near_bb_main=len(near), near_statistics=stats, recorded_rounds=len(rounds),
                ends_without_launch=len(ends)-len(checked), launches_without_end=len(rounds)-len(checked),
                missing_own_pose=sum(x['own_distance_m'] is None for x in checked),
                tracking_drops=dict(drops), received_status=status, received_summary=final,
                count_mismatches=mismatches, contacts=list(contacts.values()),
                damage_items=list(losses.values()), trajectories=checked)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('replay', type=Path)
    parser.add_argument('--out', type=Path, required=True, help='new JSON file')
    parser.add_argument('--radius-m', type=float, default=1250.)
    args = parser.parse_args()
    report = review(iter_frames(args.replay, strict=True, with_tracks=False), args.radius_m)
    text = json.dumps(report,ensure_ascii=False,allow_nan=False,indent=2)
    with args.out.open('x',encoding='utf-8') as stream:
        stream.write(text+'\n')
    print(json.dumps({k:report[k] for k in ('capture','near_bb_main','near_statistics','count_mismatches')}))


if __name__ == '__main__':
    main()
