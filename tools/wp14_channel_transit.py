"""WP14 test 1: do surveyed narrow channels (1.5-2.2 km) still pass, and at high speed?

Closed loop through the real live stack (ShoreMeasurement -> ShoreCombatPilot -> CombatLoop ->
DirectorTrainingBridge with the exact field -> JS director/worker -> validate_navigation), with a
synthetic actuator (ack delay) and the motion model as plant. Contact is judged on the source
minimap pixels (SourceHullOracle swept lower bound), never on the planner's own field.

Fixture per channel and direction: start 5 km (or 3 km) upstream on a clear straight run-in at
steady full speed, aligned with the channel axis (+/-15..60 deg if needed); the strategic
destination is up to 3 km past the far end. Reported: goal reached, min swept clearance, speed
through the bottleneck, elapsed vs the ideal at 34 kn along the route.
"""
import argparse, json, math, sys, time
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'tools'))
import tools.probe_field_high_speed as P

ARCHIVE = {'IDS_SPACES/22_TIERRA_DEL_FUEGO': 'asymmetric-battle-20261206T110517292028Z',
           'IDS_SPACES/23_SHARDS': 'asymmetric-battle-20261205T204707886117Z',
           'IDS_SPACES/18_NE_ICE_ISLANDS': 'asymmetric-battle-20261206T123500505983Z',
           'IDS_SPACES/28_NAVAL_MISSION': 'asymmetric-battle-20261206T115039831415Z'}
SHELL = 'wp6-s4-shards-20261207T074205Z'   # shore-training capture: synthetic actuator scope only
CASE = {}


class ShellMeasurement(P.ShoreMeasurement):
    """The shell's recorded spawn is checked in the borrowed map's kilometres (48 km maps differ)."""

    def __init__(self, plan, folder, w, f, *args, **kw):
        own = next(s for s in w.ships if s.own)
        plan = dict(plan, spawn=dict(plan['spawn'], x=own.map_xy[0] * w.map_width_km,
                                     north=(1 - own.map_xy[1]) * w.map_height_km))
        super().__init__(plan, folder, w, f, *args, **kw)


def fixture(field, map_name, angle, origin, upstream=False):
    site, direction = CASE['site'], CASE['direction']
    center = np.asarray(site['center']); axis = np.asarray(site['principal_axis_en']) * direction
    half = site['ridge_extent_km'] / 2
    entry, exit_ = center - axis * half, center + axis * half
    inside = lambda p: abs(p[0]) < field.width / 2 - .3 and abs(p[1]) < field.height / 2 - .3
    clear = lambda a, b, need: all(inside(p) and field.at(*p) >= need for p in np.linspace(a, b, 80))
    goal = None
    for run in (3., 2., 1.5, 1., .5, 0.):
        g = exit_ + axis * run
        if inside(g) and field.at(*g) >= .5 and clear(exit_, g, .25):
            goal = g; break
    if goal is None:
        raise ValueError('no clear water past the channel exit')
    for length in (5.1, 3.):
        for offset in (0, 15, -15, 30, -30, 45, -45, 60, -60):
            t = math.radians(offset)
            along = np.array([axis[0] * math.cos(t) - axis[1] * math.sin(t), axis[0] * math.sin(t) + axis[1] * math.cos(t)])
            start = entry - along * length
            if clear(start, entry, .45):
                CASE['fixture'] = dict(run_in_km=length, offset_deg=offset, goal_past_exit_km=float(np.linalg.norm(goal - exit_)))
                return start, math.atan2(along[0], along[1]), goal
    raise ValueError('no clear straight run-in to the channel entrance')


def summarize(result, site):
    trace = result['trace']
    center = np.asarray(site['center'])
    near = [r for r in trace if math.hypot(r['x'] - center[0], r['n'] - center[1]) <= max(1., site['ridge_extent_km'] / 2 + .3)]
    path = sum(math.hypot(b['x'] - a['x'], b['n'] - a['n']) for a, b in zip(trace, trace[1:]))
    elapsed = trace[-1]['t'] if trace else None
    return {'reason': result['reason'], 'reached': result['reason'] == 'goal_reached',
            'min_source_sweep_km': result['minimum_source_sweep_km'],
            'min_speed_in_bottleneck_kn': min((r['speed'] for r in near), default=None),
            'mean_speed_in_bottleneck_kn': (sum(r['speed'] for r in near) / len(near)) if near else None,
            'entry_reviews':sum(r.get('channel_entry') is not None for r in trace),
            'entry_admitted':sum(bool((r.get('navigation_guard') or {}).get('entryProgram')) for r in trace),
            'bottleneck_samples': len(near), 'elapsed_s': elapsed, 'sailed_km': path,
            'ideal_s_at_34kn': path / (34 * .0026854) if path else None,
            'gear_profile': sorted({r['applied_gear'] for r in trace}),
            'max_abs_rudder': max((abs(r['applied_rudder']) for r in trace), default=None),
            'collision_predicted_first_s': result['first_collision_predicted_s'],
            'states': sorted({str(r['state']) for r in trace}),
            'failure': (result.get('failure') or {}).get('stack', '')[-600:] or None}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--delay', type=float, default=.5, help='synthetic ack delay (s)')
    ap.add_argument('--only', type=int, nargs='*')
    ap.add_argument('--output', type=Path, default=ROOT / 'output/wp-reports/WP14-channel-transit.json')
    args = ap.parse_args()
    P.channel_fixture = fixture
    P.ShoreMeasurement = ShellMeasurement
    survey = json.loads((ROOT / 'output/wp-reports/C1-real-narrow-channels.json').read_text(encoding='utf8'))
    rows = []
    for i, site in enumerate(survey):
        if args.only and i not in args.only:
            continue
        for direction in (1, -1):
            key = f'channel-{i}-{"fwd" if direction > 0 else "rev"}'
            P.SITES[key] = SHELL; P.BORROW[key] = ARCHIVE[site['map']]
            CASE.clear(); CASE.update(site=site, direction=direction)
            t = time.time()
            result = P.run(4, 0., [0., 0., 0.], args.delay, key, upstream=True)
            row = {'index': i, 'map': site['map'], 'width_km': round(site['measured_width_km'], 3), 'direction': direction,
                   'fixture': CASE.get('fixture'), 'wall_s': round(time.time() - t, 1), **summarize(result, site)}
            rows.append(row)
            print(json.dumps({k: row[k] for k in ('index', 'map', 'width_km', 'direction', 'reason', 'min_source_sweep_km',
                                                  'min_speed_in_bottleneck_kn', 'elapsed_s', 'ideal_s_at_34kn', 'wall_s')}), flush=True)
            args.output.write_text(json.dumps(rows, indent=1), encoding='utf8')


if __name__ == '__main__':
    main()
