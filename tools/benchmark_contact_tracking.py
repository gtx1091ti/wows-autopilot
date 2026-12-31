"""Replay existing sandbox contacts through the production estimator without any input.

The timed region contains ContactTracks.observe only. World parsing, original
SurfaceCourse filtering, file IO, and allocations of the replay frames happen
outside that region. Memory is measured on a separate pass.
"""
import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
import gc
import json
import math
from pathlib import Path
import statistics
import sys
import time
import tracemalloc
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.contact_replay import SightReview
from wows_autopilot.contact_tracks import ContactTracks
from wows_autopilot.main_factory import load_main_models
from wows_autopilot.sandbox_replay_codec import iter_frames
from wows_autopilot.surface_course import SurfaceCourse


def quantiles(values):
    if not values:
        return None
    v = sorted(values)
    return {k: round(v[math.ceil(len(v)*f)-1],4)
            for k,f in [('p50',.5),('p95',.95),('p99',.99),('max',1.)]}


def source(path, models):
    last = -1
    states = 0
    review = SightReview(models)
    coarse = {}
    own_ship = NS(entity_id=-1, own=True, alive=True, team_id=0)
    rows = []
    for row in iter_frames(path, with_tracks=False, strict=True):
        states += sum(1 for _ in review.update(row))
        seq, t = row.get('source_frame'), row.get('game_clock')
        if type(seq) is not int or seq <= last or type(t) not in (int,float):
            continue
        last = seq
        sb = row.get('sandbox') or {}
        arena = sb.get('map') or {}
        w, h = arena.get('width_km'), arena.get('height_km')
        ships = [q for q in sb.get('ships',()) if q.get('observation')=='current'
                 and q.get('alive') and q.get('x') is not None and q.get('y') is not None]
        own = next((s for s in ships if s.get('team')=='own'), None)
        if not w or not h or not own:
            continue
        target = row.get('target_id')
        r = (row.get('weapon_ranges') or {}).get('main_range_km')
        vessels, current = [], {}
        for q in ships:
            if q.get('team')!='enemy' or q.get('hp')==0:
                continue
            k = int(q['id'])
            x, y = q['x'], q['y']
            distance = math.hypot((x-own['x'])*w,(y-own['y'])*h)
            tracker = current[k] = coarse.get(k) or SurfaceCourse()
            v = tracker.observe(t,(x-.5)*w,(.5-y)*h,q.get('heading'))
            vessels.append(NS(entity_id=k, team_id=1, own=False, alive=True, hp=q.get('hp'),
                kind=q.get('kind'), parameter_id=q.get('parameter_id'),
                map_xy=(x,y), heading_degrees=q.get('heading'), distance_km=distance,
                map_velocity_xy=(v[0]/w,-v[1]/h) if v else None))
        coarse = current
        rows.append((seq,t,w,h,int(target) if target is not None else None,r,own_ship,vessels))
    return rows, states


def select(rows, mode):
    for seq,t,w,h,target,r,own,vessels in rows:
        visible = [v for v in vessels if mode=='all' or
                   (mode=='single' and v.entity_id==target) or
                   (mode=='range' and r and v.distance_km<=r)]
        world = NS(sequence=seq, game_clock=t, map_width_km=w, map_height_km=h,
                   ships=(own,*visible), native_unit_km=.03)
        frame = dict(visible_ships=[dict(uiId=v.entity_id,alive=True) for v in visible])
        yield world, frame


def profile(trials, models, repeat):
    duration = sum(rows[-1][0].game_clock-rows[0][0].game_clock for rows in trials if rows)
    counts = [len(q[0].ships)-1 for rows in trials for q in rows]
    costs, cpu = [], []
    for turn in range(1+repeat):
        gc.collect()
        begin = time.process_time_ns()
        for rows in trials:
            memory = ContactTracks()
            for world,frame in rows:
                start = time.perf_counter_ns()
                memory.observe(world,frame,models)
                elapsed = time.perf_counter_ns()-start
                if turn:
                    costs.append(elapsed/1.e6)
        if turn:
            cpu.append((time.process_time_ns()-begin)/1.e6)
    del memory
    gc.collect()
    tracemalloc.start()
    try:
        for rows in trials:
            memory = ContactTracks()
            for world,frame in rows:
                memory.observe(world,frame,models)
            del memory
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    maximum = max(counts)
    busiest = [x for x,n in zip(costs,counts*repeat) if n==maximum]
    return dict(frames=len(counts), trace_seconds=round(duration,3),
                core_ms_per_game_second=round(statistics.mean(cpu)/duration,5),
                peak_traced_bytes=peak, peak_visible=maximum, all_frames_ms=quantiles(costs),
                peak_load_ms=quantiles(busiest))


def coverage(trials, models):
    completed = []
    for rows in trials:
        memory, active = ContactTracks(), {}
        for world,frame in rows:
            ids = memory.observe(world,frame,models)
            for k,entry in list(active.items()):
                if k not in ids or memory.contacts[k].generation!=entry['generation']:
                    completed.append(active.pop(k))
            for key in ids:
                c = memory.contacts[key]
                t = world.game_clock
                e = active.setdefault(key,dict(generation=c.generation,first=t,last=t,
                    observations=0,fixes=set(),solved=None,reappeared=c.first_seen<t))
                e['last'] = t
                if t-e['first']<=2.:
                    e['observations'] += 1
                    e['fixes'].add(c.marker[:2])
                if (e['solved'] is None and not c.pending_return and c.map.state
                        and c.map.state.time>=e['first']):
                    e['solved'] = t-e['first']
        completed.extend(active.values())
    def summarize(items):
        groups, times = Counter(), []
        for e in items:
            if e['solved'] is not None and e['solved']<=2.:
                times.append(e['solved'])
                groups['usable_by_2s'] += 1
            elif e['last']-e['first'] < 2.:
                groups['lost_before_deadline'] += 1
            elif e['observations'] < 3:
                groups['missing_frames'] += 1
            elif len(e['fixes']) < 3:
                groups['insufficient_independent_positions'] += 1
            else:
                groups['unresolved_or_late'] += 1
        return dict(total=len(items), counts=dict(groups), initial_seconds=quantiles(times))
    return dict(all=summarize(completed),cold=summarize([x for x in completed if not x['reappeared']]),
                return_visits=summarize([x for x in completed if x['reappeared']]))


def forecast_errors(trials, models):
    """Map-only forward test. Score later, never interpolate the estimator input."""
    horizons = (1., 2., 5., 8.)
    errors = defaultdict(lambda: ([], []))

    def score(rows):
        ts = [row[0] for row in rows]
        for i, (t,x,n,v,state,start) in enumerate(rows):
            if not v or state is None or state.time != t:
                continue
            for h in horizons:
                j = bisect_left(ts, t+h, i+1)
                if j == len(rows):
                    break
                a,b = rows[j-1],rows[j]
                f = (t+h-a[0])/(b[0]-a[0])
                ref = (a[1]+f*(b[1]-a[1]), a[2]+f*(b[2]-a[2]))
                base = math.dist(ref,(x+v[0]*h,n+v[1]*h))*1000.
                fresh = math.dist(ref,state.forecast(h)[:2])*1000.
                for phase in ('all', 'first_2s' if t-start<=2. else 'later'):
                    old,new = errors[phase,h]
                    old.append(base)
                    new.append(fresh)

    for batch in trials:
        tracks, active = ContactTracks(), {}
        for world,frame in batch:
            tracks.observe(world,frame,models)
            t = world.game_clock
            for key in list(active):
                c = tracks.contacts.get(key)
                if (not c or not c.visible or c.pending_return or
                        c.generation != active[key][0]):
                    score(active.pop(key)[1])
            for ship in world.ships:
                if ship.own:
                    continue
                c = tracks.current_contact(ship)
                if not c or c.pending_return or not c.map_position or c.map_position[0]!=t:
                    continue
                _,series = active.setdefault(ship.entity_id,(c.generation,[]))
                if series and t-series[-1][0]>1.1:
                    score(series)
                    series.clear()
                _,x,n = c.map_position
                v = ship.map_velocity_xy
                velocity = (v[0]*world.map_width_km,-v[1]*world.map_height_km) if v else None
                series.append((t,x,n,velocity,c.map.state,c.first_seen))
        for _,series in active.values():
            score(series)

    def stats(values):
        return dict(mean_m=round(statistics.mean(values),3),
                    p90_m=round(sorted(values)[math.ceil(.9*len(values))-1],3))
    return {f'{phase}_{h:g}s':dict(n=len(old),constant=stats(old),tracked=stats(new))
            for (phase,h),(old,new) in sorted(errors.items())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths',type=Path,nargs='+')
    parser.add_argument('--repeat',type=int,default=4)
    parser.add_argument('--forecast',action='store_true',
                        help='also score future map-only positions on uninterrupted observations')
    args=parser.parse_args()
    if args.repeat<1:
        parser.error('repeat must be a positive count')
    models = load_main_models(ROOT)
    data = [source(p,models) for p in args.paths]
    rows = [s for s,_ in data if s]
    if not rows:
        parser.error('no observed live-ship frames with a measured arena')
    report = dict(captures=len(rows), reconstructed_sight_states=sum(v for _,v in data))
    for mode in ('single','range','all'):
        batches = [list(select(item,mode)) for item in rows]
        report[mode] = profile(batches, models, args.repeat)
        if mode=='all':
            report['observability'] = coverage(batches, models)
            if args.forecast:
                report['forecast'] = forecast_errors(batches,models)
    print(json.dumps(report,indent=2))


if __name__=='__main__':
    main()
