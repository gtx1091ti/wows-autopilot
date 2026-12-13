"""WP14 test 2: can the runtime motion model predict the next seconds from ANY live state?

For every archived live battle, each 0.5 s tactical record carries the runtime's own causal
state estimate (`observed_motion`: pose, speed, rudder position, yaw rate, engine state) and the
game's latched controls (`observed_controls`). From each anchor we roll the shared runtime model
forward with the controls the game actually held over the window (changes applied at the first
sample that shows them, so up to 0.5 s late), and compare with the recorded state h seconds later.

Read-only: no game input, no runtime change.
"""
import argparse, glob, json, math, os, sys
from collections import defaultdict
from dataclasses import fields, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.control_rollout import Controls, MotionState
from wows_autopilot.motion_runtime import load_shared_motion

HORIZONS = (2, 4, 6, 8, 10, 15)
STATE_FIELDS = {f.name for f in fields(MotionState)}


def signed(a):
    return (a + 180) % 360 - 180


def load_series(path):
    rows = []
    with open(path, encoding='utf8') as stream:
        for line in stream:
            if '"tactical_decision"' not in line:
                continue
            r = json.loads(line)
            v = ((r.get('navigation') or {}).get('latest_execution_validation') or {})
            m, c, t = v.get('observed_motion'), v.get('observed_controls'), v.get('observed_game_clock')
            if not (m and c and isinstance(t, (int, float))):
                continue
            state = MotionState(**{k: (tuple(m[k]) if k == 'contact_velocity' and m[k] is not None else m[k])
                                   for k in m if k in STATE_FIELDS})
            rows.append((t, state, Controls(c['telegraph'], c['rudder'])))
    rows.sort(key=lambda r: r[0])
    out, seen = [], set()
    for row in rows:
        if row[0] in seen:
            continue
        seen.add(row[0]); out.append(row)
    return out


def predict(model, series, i, end_time, dt=.1):
    t, state, _ = series[i]
    j = i
    while j + 1 < len(series) and series[j + 1][0] <= end_time + 1e-9:
        span = series[j + 1][0] - series[j][0]
        controls = series[j][2]
        remaining = span
        while remaining > 1e-9:
            step = min(dt, remaining)
            state = model.advance(state, controls, step)
            remaining -= step
        j += 1
    return state, j


def band(value, edges, labels):
    for edge, label in zip(edges, labels):
        if value < edge:
            return label
    return labels[-1]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--trials', default='evidence/telemetry/trials/*/director-training.jsonl')
    ap.add_argument('--output', type=Path, default=ROOT / 'output/wp-reports/WP14-forecast-audit.json')
    ap.add_argument('--stride', type=int, default=2, help='anchor every N records (0.5 s each)')
    args = ap.parse_args()
    models = {}
    stats = defaultdict(list)
    worst = defaultdict(list)
    anchors = 0
    contacts = defaultdict(int)
    for path in sorted(glob.glob(str(ROOT / args.trials))):
        series = load_series(path)
        if len(series) < 10:
            continue
        name = os.path.basename(os.path.dirname(path))
        folder = Path(path).parent
        summary_path = folder/'director-training-summary.json'
        expected = json.loads(summary_path.read_bytes()).get('motion_model_identity') if summary_path.exists() else None
        snapshot = folder/'source-snapshot'
        source = snapshot if expected and (snapshot/'output/live-motion-profile.json').exists() else ROOT
        model, bundle = load_shared_motion(source,candidate_path=expected['candidate_path'] if expected else None)
        if expected and any(bundle['identity'][k]!=expected[k] for k in ('candidate_sha256','profile_sha256')):
            raise ValueError(f'{name}: recorded model and profile hashes do not match')
        models[name] = {'identity':bundle['identity'],'verified_against_summary':bool(expected)}
        for i in range(0, len(series), args.stride):
            t0, s0, c0 = series[i]
            if s0.obstructed:
                continue
            anchors += 1
            for h in HORIZONS:
                target = t0 + h
                k = next((k for k in range(i + 1, len(series)) if series[k][0] >= target - .26), None)
                if k is None or abs(series[k][0] - target) > .26:
                    break
                # The window must be a continuous record (no gap > 1.2 s) without contact.
                if any(series[q + 1][0] - series[q][0] > 1.2 or series[q][1].obstructed for q in range(i, k)):
                    break
                # Collisions (land or ship) decelerate faster than any engine order can (measured commanded
                # stop/reverse from >15 kn: min -3.2 kn/s); the plant model is not a contact model.
                if any((series[q + 1][1].speed_knots - series[q][1].speed_knots) / max(.1, series[q + 1][0] - series[q][0]) < -4.0
                       for q in range(i, k)):
                    contacts[h] += 1
                    break
                predicted, _ = predict(model, series, i, series[k][0])
                truth = series[k][1]
                dx, dn = predicted.x - truth.x, predicted.north - truth.north
                a = math.radians(truth.heading_deg)
                along = (dx * math.sin(a) + dn * math.cos(a)) * 1000
                cross = (dx * math.cos(a) - dn * math.sin(a)) * 1000
                changed = any(series[q][2] != c0 for q in range(i, k + 1))
                rudder_changed = any(series[q][2].rudder != c0.rudder for q in range(i, k + 1))
                gear_changed = any(series[q][2].telegraph != c0.telegraph for q in range(i, k + 1))
                row = dict(pos=math.hypot(dx, dn) * 1000, along=along, cross=cross,
                           hdg=signed(predicted.heading_deg - truth.heading_deg),
                           spd=predicted.speed_knots - truth.speed_knots)
                keys = [('all',),
                        ('speed', band(abs(s0.speed_knots), (5, 15, 25), ('<5', '5-15', '15-25', '>=25'))),
                        ('rudder_cmd', c0.rudder), ('telegraph', c0.telegraph),
                        ('turning', 'yaw>1.5' if abs(s0.yaw_rate_deg_s) > 1.5 else 'straight'),
                        ('control_change', 'rudder+gear' if rudder_changed and gear_changed else
                         'rudder' if rudder_changed else 'gear' if gear_changed else 'none'),
                        ('reverse', s0.speed_knots < -.5)]
                for key in keys:
                    stats[(h,) + key].append(row)
                worst[h].append((row['pos'], name, round(t0, 1), round(s0.speed_knots, 1), c0.telegraph, c0.rudder,
                                 round(s0.yaw_rate_deg_s, 2), changed, round(row['hdg'], 1), round(row['spd'], 1)))

    def summary(rows):
        def pct(values, q):
            values = sorted(values)
            return values[min(len(values) - 1, int(q * len(values)))]
        out = {'n': len(rows)}
        for f in ('pos', 'along', 'cross', 'hdg', 'spd'):
            mags = [abs(r[f]) for r in rows]
            out[f] = {'p50': round(pct(mags, .5), 2), 'p95': round(pct(mags, .95), 2), 'max': round(max(mags), 2)}
        out['along_bias'] = round(sum(r['along'] for r in rows) / len(rows), 2)
        out['hdg_bias'] = round(sum(r['hdg'] for r in rows) / len(rows), 3)
        out['spd_bias'] = round(sum(r['spd'] for r in rows) / len(rows), 3)
        return out

    identities = list({json.dumps(m['identity'],sort_keys=True):m['identity'] for m in models.values()}.values())
    report = {'model_identity': identities[0] if len(identities)==1 else None, 'models_by_capture':models,
              'anchors': anchors, 'horizons_s': HORIZONS,
              'units': {'pos/along/cross': 'm', 'hdg': 'deg', 'spd': 'kn'},
              'control_timing': 'observed latched controls, change applied at first sample showing it (<=0.5 s late)',
              'groups': {}, 'worst': {}}
    report['excluded_contact_windows'] = dict(contacts)
    for key in sorted(stats, key=lambda k: tuple(str(x) for x in k)):
        report['groups']['|'.join(map(str, key))] = summary(stats[key])
    for h in HORIZONS:
        report['worst'][h] = sorted(worst[h], reverse=True)[:12]
    args.output.write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding='utf8')
    for h in HORIZONS:
        g = report['groups'].get(f'{h}|all')
        if g:
            print(f"h={h:>2}s n={g['n']:>5} pos p50/p95/max {g['pos']['p50']}/{g['pos']['p95']}/{g['pos']['max']} m  "
                  f"cross p95 {g['cross']['p95']} m  hdg p95 {g['hdg']['p95']} deg  spd p95 {g['spd']['p95']} kn  "
                  f"bias along {g['along_bias']} hdg {g['hdg_bias']} spd {g['spd_bias']}")


if __name__ == '__main__':
    main()
