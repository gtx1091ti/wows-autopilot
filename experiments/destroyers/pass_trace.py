"""Produce anonymous, locally aligned time series from completed lab recordings.

Time is measured in ms relative to the first launch command. Coordinates are
metres, rotated once so the own heading at that command points up. Record the
first sighting and last moving point of each ray. Never invent later hits.
"""
import argparse
from collections import Counter
import json
from math import degrees
from pathlib import Path

from .motion import centre, difference, unit
from .stream import load_pass
from .training import OUT
from .training_input import point


def compact(tag, archive):
    rows, trace, samples, launches, reloads, rays, _ = load_pass(tag, archive)
    first = samples[launches[0]]
    start = first.row['time']
    axis = first.self_state.heading_deg
    base = centre(first.self_state)
    enemy = str(first.row['opponent'])
    parameter = first.row['poses'][enemy]['parameter']

    def ms(epoch):
        return round((epoch - start)*1000)

    def xy(p):
        return [round(z*1000, 1) for z in (p-base).rotated(-axis)]

    def angle(rad):
        return round(difference(degrees(rad), axis), 2)

    markers = []
    own, other, helm = [], [], []
    event = []
    last_helm = slot = last_pose = last_trigger = None
    prev, span = None, 0.
    exact = set(launches + [j for _, _, j, _ in reloads])
    buttons = [(k, z) for k, d in trace.items() for z in d['actions'] if isinstance(z, str)]
    counts = Counter(z for _, z in buttons)
    move = next(k for k, d in trace.items() if d['actions'])
    selection = next((k for k,z in buttons if z=='3'), None)
    time_select = ms(trace[selection]['game']) if selection else None
    # Keep a short approach segment before the first automatic slot input,
    # or the last turn if the operator prepared the slot before the trial.
    begin = max(ms(trace[move]['game']), time_select-1750 if time_select is not None else -6000)
    # Only use the visible contact. At a loss the sample series ends.
    for r in rows:
        at = ms(r['time'])
        if at < begin - 400 or at > 16000:
            continue
        here = r['poses'][str(r['self'])]
        there = r['poses'].get(enemy)
        if there:
            if last_pose != there['pos']:
                other.append([at, *xy(point(there['pos'])), angle(there['yaw'])])
                last_pose = there['pos']
        elif last_pose is not None:
            break
        if r['slot'] != slot:
            event.append([at, r['slot']])
            slot = r['slot']
        k = r['seq']
        command = trace.get(k)
        if command:
            phase = command['order']['phase']
            if phase != last_trigger and phase != 'hold':
                markers.append([at, phase])
                last_trigger = phase
        left = next(c['state'] for c in r['controls'] if c['type']==1)
        if left != last_helm:
            helm.append([at, left])
            last_helm = left
        period = 30 if -1200 <= at <= 1350 else (85 if -4500 < at < 11000 else 180)
        if prev is None or at-prev >= period or k in exact:
            tubes = sorted((q['index'], angle(q['yaw'])) for q in r['tubes'] if q['y']==0)
            if len(tubes) != 2:
                raise ValueError('starboard mount count changed')
            own.append([at, *xy(point(here['pos'])), angle(here['yaw']), angle(r['camera']['yaw']),
                        tubes[0][1], tubes[1][1], bool((r.get('lock') or 0)&4)])
            prev = at
        span = at
    ribbons = max((r['ribbons'] for r in rows), key=len)
    hits = sorted(ms(t) for t, code in ribbons if code==1)
    sunk = next((ms(t) for t,c in ribbons if c==5), None)
    points = [[ms(ray.start), ms(ray.end), *xy(ray.source), *xy(ray.final)] for ray in rays]
    fire = []
    for i, seq in enumerate(launches):
        s = samples[seq]
        rel = point(s.row['poses'][enemy]['pos'])-centre(s.self_state)
        ahead = rel.dot(unit(s.self_state.heading_deg))
        fire.append([ms(s.row['time']), ms(reloads[i][0]), round(1000*rel.norm()),
                     round(1000*ahead), round(s.self_state.speed_knots, 1)])
    ended = ms(rows[-1]['time'])
    if not other or not own or len(fire)!=2 or counts['press']!=2 or len(hits)>6:
        raise ValueError('incomplete evidence')
    return dict(case=tag[-1].upper(), target=parameter, ships=own, targetPos=other,
                turns=helm, phases=markers, slots=event, rays=points, fire=fire,
                start=begin, end=min(ended, max(span, (sunk or 0)+100)),
                switch=time_select, hits=hits, sunk=sunk, helm=counts['q']+counts['e'])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('tag', nargs='+')
    p.add_argument('--archive', type=Path, default=OUT/'observer-raw')
    p.add_argument('--out', type=Path, required=True)
    args = p.parse_args()
    data = [compact(tag, args.archive) for tag in args.tag]
    args.out.write_text(json.dumps(data, separators=(',', ':'), allow_nan=False)+'\n', encoding='utf8')
    for item in data:
        print(item['case'], len(item['ships']), len(item['targetPos']), item['slots'],
              item['fire'], item['hits'], item['sunk'])


if __name__ == '__main__':
    main()
