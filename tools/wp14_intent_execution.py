"""WP14 test 3: what can the ship do from a given state, and does an intent arrive when predicted?

A. Envelope from the shared runtime model (Schlieffen, v8): from steady states at several speeds,
   time to turn 30/60/90/180 deg at full rudder, advance/transfer at 90 deg, tactical diameter,
   stop and acceleration times.
B. Closed loop with a perturbed plant. The "real ship" is the runtime model with per-run errors
   (yaw response scale, speed scale, input latency, sampling) sized so that its open-loop error
   matches the live forecast audit (WP14-forecast-audit.json). The controller is the existing
   model-predictive HeadingCaptureController fed every 0.5 s. The prediction T_hat is the same
   controller run on the nominal model at t0. We report |T_actual - T_hat|, overshoot and the
   final heading error over random states and heading changes.

Read-only: no game input.
"""
import argparse, json, math, random, sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.control_rollout import Controls, MotionState
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.heading_capture import HeadingCaptureController, signed


def steady(model, gear, seconds=120.):
    s = MotionState(0., 0., 0., 0., 0., 0., engine_power=0., engine_previous_gear=0)
    c = Controls(gear, 0)
    for _ in range(int(seconds / .1)):
        s = model.advance(s, c, .1)
    return s


def envelope(model):
    rows = []
    for gear in (1, 2, 3, 4):
        s0 = steady(model, gear)
        for rudder in (2, 1):
            s, t, turned, marks, at90 = replace(s0, x=0., north=0.), 0., 0., {}, None
            path = []
            while t < 240 and turned < 360:
                n = model.advance(s, Controls(gear, rudder), .1)
                turned += signed(n.heading_deg - s.heading_deg); s = n; t += .1
                path.append((s.x, s.north))
                for m in (30, 60, 90, 180):
                    if m not in marks and turned >= m:
                        marks[m] = round(t, 1)
                        if m == 90:
                            at90 = (round(s.north * 1000), round(s.x * 1000))
                        if m == 180:
                            diameter = round(abs(s.x) * 1000)
            rows.append({'gear': gear, 'steady_speed_kn': round(s0.speed_knots, 1), 'rudder': rudder,
                         'time_to_turn_s': marks, 'advance_transfer_at_90_m': at90,
                         'tactical_diameter_m': diameter if 180 in marks else None,
                         'speed_after_180_kn': round(s.speed_knots, 1)})
    stops = []
    for start_gear in (4, 2):
        s0 = steady(model, start_gear)
        for order in (0, -1):
            s, t, dist = s0, 0., 0.
            while s.speed_knots > .5 and t < 200:
                n = model.advance(s, Controls(order, 0), .1)
                dist += math.hypot(n.x - s.x, n.north - s.north); s = n; t += .1
            stops.append({'from_gear': start_gear, 'from_kn': round(s0.speed_knots, 1), 'order': order,
                          'time_to_stop_s': round(t, 1), 'distance_m': round(dist * 1000)})
    accel = []
    s, t, marks = MotionState(0., 0., 0., 0., 0., 0., engine_power=0., engine_previous_gear=0), 0., {}
    while t < 200 and len(marks) < 4:
        s = model.advance(s, Controls(4, 0), .1); t += .1
        for v in (10, 20, 25, 30):
            if v not in marks and s.speed_knots >= v:
                marks[v] = round(t, 1)
    accel.append({'from': 'stop', 'order': 4, 'time_to_kn_s': marks})
    return {'turning': rows, 'stopping': stops, 'acceleration': accel}


class PerturbedPlant:
    """The runtime model with explicit, bounded errors standing in for the real ship."""

    def __init__(self, model, rng, yaw_scale, speed_scale, latency):
        self.model, self.yaw, self.speed, self.latency = model, yaw_scale, speed_scale, latency

    def advance(self, s, c, dt):
        n = self.model.advance(s, c, dt)
        dh = signed(n.heading_deg - s.heading_deg) * self.yaw
        dv = (n.speed_knots - s.speed_knots) + (self.speed - 1) * n.speed_knots * dt / 12.
        ratio = (s.speed_knots + dv) / n.speed_knots if abs(n.speed_knots) > .3 else 1.
        dx, dn = (n.x - s.x) * ratio, (n.north - s.north) * ratio
        return replace(n, heading_deg=(s.heading_deg + dh) % 360, speed_knots=s.speed_knots + dv, x=s.x + dx, north=s.north + dn)


def run_capture(controller_model_params, kinematics, plant, s0, current, target, latency, horizon=120., tol=2.):
    ctl = HeadingCaptureController(controller_model_params, kinematics=kinematics, tolerance_deg=1.)
    ctl.set_target(target, s0.heading_deg)
    s, applied, t, next_decision = s0, current, 0., 0.
    pending = []  # (time_effective, Controls)
    arrived, overshoot, start_sign = None, 0., math.copysign(1, signed(target - s0.heading_deg))
    while t < horizon:
        if t >= next_decision - 1e-9:
            out = ctl.update(s, applied if not pending else pending[-1][1], t)
            wanted = Controls(applied.telegraph, out['rudder_command'])
            last = pending[-1][1] if pending else applied
            if wanted.rudder != last.rudder:  # one discrete step per decision, like the input layer
                step = 1 if wanted.rudder > last.rudder else -1
                pending.append((t + latency, Controls(last.telegraph, last.rudder + step)))
            next_decision = t + .5
        while pending and pending[0][0] <= t + 1e-9:
            applied = pending.pop(0)[1]
        s = plant.advance(s, applied, .1); t += .1
        err = signed(target - s.heading_deg)
        if arrived is None and abs(err) <= tol:
            arrived = t
        if arrived is not None:
            overshoot = max(overshoot, -start_sign * err)
            if t - arrived > 15:
                break
    return {'arrived_s': arrived, 'overshoot_deg': overshoot, 'final_error_deg': signed(target - s.heading_deg),
            'final_speed_kn': s.speed_knots}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--runs', type=int, default=400)
    ap.add_argument('--seed', type=int, default=20261209)
    ap.add_argument('--output', type=Path, default=ROOT / 'output/wp-reports/WP14-intent-execution.json')
    args = ap.parse_args()
    model, bundle = load_shared_motion(ROOT)
    report = {'model_identity': bundle['identity'], 'envelope': envelope(model)}
    rng = random.Random(args.seed)

    # Calibrate the plant error so its open-loop 4 s / 10 s heading and speed errors match the live audit p95.
    audit = json.loads((ROOT / 'output/wp-reports/WP14-forecast-audit.json').read_text(encoding='utf8'))
    live = {h: audit['groups'][f'{h}|speed|>=25'] for h in (4, 10)}
    yaw_sd, speed_sd = .07, .03
    report['plant_error_model'] = {'yaw_scale': f'N(1,{yaw_sd})', 'speed_scale': f'N(1,{speed_sd})',
                                   'latency_s': 'U(0.12,0.62) + 0.5 s decision period',
                                   'live_reference_p95_speed>=25': {h: {'hdg': live[h]['hdg']['p95'], 'pos': live[h]['pos']['p95']} for h in live}}
    # open-loop check of the plant error against the live audit
    check = {4: [], 10: []}
    for _ in range(300):
        gear = rng.choice((2, 3, 4)); rudder = rng.choice((-2, -1, 0, 1, 2))
        s0 = steady(model, gear, 90)
        warm = rng.uniform(0, 8)
        for _ in range(int(warm / .1)):
            s0 = model.advance(s0, Controls(gear, rudder), .1)
        plant = PerturbedPlant(model, rng, rng.gauss(1, yaw_sd), rng.gauss(1, speed_sd), 0)
        a = b = s0
        for k in range(1, 101):
            a = model.advance(a, Controls(gear, rudder), .1); b = plant.advance(b, Controls(gear, rudder), .1)
            if k in (40, 100):
                check[k // 10].append((abs(signed(a.heading_deg - b.heading_deg)), math.hypot(a.x - b.x, a.north - b.north) * 1000))
    pct = lambda v, q: sorted(v)[int(q * (len(v) - 1))]
    report['plant_open_loop_p95'] = {h: {'hdg': round(pct([x[0] for x in v], .95), 2), 'pos': round(pct([x[1] for x in v], .95), 1)} for h, v in check.items()}

    results = []
    for _ in range(args.runs):
        gear = rng.choice((1, 2, 3, 4, 4, 4))
        s0 = steady(model, gear, 90)
        r0 = rng.choice((-2, -1, 0, 0, 1, 2))
        for _ in range(int(rng.uniform(0, 6) / .1)):
            s0 = model.advance(s0, Controls(gear, r0), .1)
        change = rng.choice((1, -1)) * rng.uniform(10, 180)
        target = (s0.heading_deg + change) % 360
        latency = rng.uniform(.12, .62)
        nominal = run_capture(model.parameters, model.kinematics, model, s0, Controls(gear, r0), target, .37)
        plant = PerturbedPlant(model, rng, rng.gauss(1, yaw_sd), rng.gauss(1, speed_sd), latency)
        actual = run_capture(model.parameters, model.kinematics, plant, s0, Controls(gear, r0), target, latency)
        results.append({'gear': gear, 'speed_kn': round(s0.speed_knots, 1), 'initial_rudder': r0, 'change_deg': round(change, 1),
                        'predicted_s': nominal['arrived_s'], 'actual_s': actual['arrived_s'],
                        'overshoot_deg': round(actual['overshoot_deg'], 2), 'final_error_deg': round(actual['final_error_deg'], 2)})
    ok = [r for r in results if r['predicted_s'] is not None and r['actual_s'] is not None]
    dt = [abs(r['actual_s'] - r['predicted_s']) for r in ok]
    rel = [abs(r['actual_s'] - r['predicted_s']) / max(3, r['predicted_s']) for r in ok]
    report['closed_loop'] = {
        'runs': len(results), 'arrived_both': len(ok),
        'never_arrived_actual': sum(r['actual_s'] is None for r in results),
        'abs_time_error_s': {'p50': round(pct(dt, .5), 2), 'p95': round(pct(dt, .95), 2), 'max': round(max(dt), 2)},
        'relative_time_error': {'p50': round(pct(rel, .5), 3), 'p95': round(pct(rel, .95), 3)},
        'overshoot_deg': {'p50': round(pct([r['overshoot_deg'] for r in ok], .5), 2), 'p95': round(pct([r['overshoot_deg'] for r in ok], .95), 2),
                          'max': round(max(r['overshoot_deg'] for r in ok), 2)},
        'final_abs_error_deg_p95': round(pct([abs(r['final_error_deg']) for r in ok], .95), 2),
        'by_speed': {}, 'worst': sorted(ok, key=lambda r: -abs(r['actual_s'] - r['predicted_s']))[:10]}
    for label, lo, hi in (('<10kn', -1, 10), ('10-20kn', 10, 20), ('>=20kn', 20, 99)):
        sub = [r for r in ok if lo <= r['speed_kn'] < hi]
        if sub:
            d = [abs(r['actual_s'] - r['predicted_s']) for r in sub]
            report['closed_loop']['by_speed'][label] = {'n': len(sub), 'abs_time_error_p95_s': round(pct(d, .95), 2),
                                                        'overshoot_p95_deg': round(pct([r['overshoot_deg'] for r in sub], .95), 2)}
    args.output.write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding='utf8')
    print(json.dumps({k: report[k] for k in ('plant_error_model', 'plant_open_loop_p95')}, ensure_ascii=False))
    print(json.dumps({k: v for k, v in report['closed_loop'].items() if k != 'worst'}, ensure_ascii=False))
    for row in report['envelope']['turning']:
        print(row)
    for row in report['envelope']['stopping'] + report['envelope']['acceleration']:
        print(row)


if __name__ == '__main__':
    main()
