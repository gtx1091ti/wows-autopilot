"""WP14 live navigation monitor (read-only): one line every N game seconds plus immediate events.

Reads the capture's director-training.jsonl as it grows. For each tactical record it takes the
runtime's own observed motion and latched controls, and the exact hull-capsule land gap from the
bound C1 field. Prints: clock, centered position, heading, speed, telegraph/rudder, director mode,
goal, navigation guard, target, capsule gap. Immediate lines for contact (obstructed), big speed
drops, guard changes to restore_maneuvering_clearance, waived hazards, and the battle end.
"""
import argparse, json, math, sys, time
from io import BytesIO
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.terrain_field import capsule_clearance
from wows_autopilot.land_distance import LandDistance


def load_field(map_name):
    manifest = json.loads((ROOT / 'output/wp-reports/C1-field-cache-bindings.json').read_text(encoding='utf8'))
    entry = next((e for e in manifest if e['map'] == map_name), None)
    if not entry:
        return None
    with np.load(BytesIO((ROOT / entry['field']).read_bytes()), allow_pickle=False) as s:
        f = LandDistance.__new__(LandDistance); f.field = s['field']
        for k in ('width', 'height', 'x0', 'n0', 'dx', 'dn'):
            setattr(f, k, float(s[k]))
    return f


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('capture')
    ap.add_argument('--every', type=float, default=10.)
    a = ap.parse_args()
    path = ROOT / 'evidence/telemetry/trials' / a.capture / 'director-training.jsonl'
    while not path.exists():
        time.sleep(2)
    print('monitor attached', a.capture, flush=True)
    field = None; w = h = None; last_print = -1e9; strat = {}; last_guard = None; last_speed = None; last_t = None
    contact_reported = False
    with open(path, encoding='utf8') as stream:
        while True:
            line = stream.readline()
            if not line:
                time.sleep(.5); continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            k = r.get('kind')
            if k == 'navigation_map_binding' and r.get('map_name') and field is None:
                w, h = r.get('width_km'), r.get('height_km')
                field = load_field(r['map_name'])
                print(f"map {r['map_name']} {w}x{h} km field={'exact' if field is not None else 'NONE'}", flush=True)
            elif k == 'director_strategy':
                p = r.get('proposal') or {}; s = p.get('strategy') or {}
                g = (s.get('navigationGuard') or {}).get('reason')
                strat = dict(mode=s.get('mode'), goal=s.get('goal'), guard=g, target=(s.get('target') or {}).get('id') if isinstance(s.get('target'), dict) else s.get('target'))
                if g != last_guard and g == 'restore_maneuvering_clearance':
                    print(f"  ! guard -> restore_maneuvering_clearance at {p.get('issuedAt')}", flush=True)
                last_guard = g
            elif k == 'tactical_decision':
                v = ((r.get('navigation') or {}).get('latest_execution_validation') or {})
                m, c, t = v.get('observed_motion'), v.get('observed_controls'), v.get('observed_game_clock')
                if not (m and c and isinstance(t, (int, float)) and w):
                    continue
                x, n = m['x'] - w / 2, m['north'] - h / 2
                gap = float(capsule_clearance(field, [(x, n, m['heading_deg'])])[0]) if field is not None else float('nan')
                sp = m['speed_knots']
                if m.get('obstructed') and not contact_reported:
                    print(f"  !! CONTACT t={t:.1f} ({x:.2f},{n:.2f}) gap={gap*1000:.0f}m sp={sp:.1f}", flush=True); contact_reported = True
                if not m.get('obstructed'):
                    contact_reported = False
                if last_speed is not None and last_t is not None and t > last_t and (last_speed - sp) / (t - last_t) > 4:
                    print(f"  !! decel {(last_speed-sp)/(t-last_t):.1f} kn/s at t={t:.1f} gap={gap*1000:.0f}m", flush=True)
                last_speed, last_t = sp, t
                waived = v.get('waived_hazards') or []
                if waived:
                    print(f"  ~ waived {len(waived)} at t={t:.1f}: {sorted({x.get('kind') for x in waived})}", flush=True)
                if t - last_print >= a.every:
                    last_print = t
                    print(f"t={t:6.1f} pos=({x:6.2f},{n:6.2f}) hdg={m['heading_deg']:5.1f} sp={sp:5.1f} tel={c['telegraph']:+d} rud={c['rudder']:+d} "
                          f"gap={gap*1000:5.0f}m {strat.get('mode')}/{strat.get('goal')} guard={strat.get('guard')} tgt={strat.get('target')}", flush=True)
            elif k in ('director_training_finished', 'director_training_failure', 'full_battle_training_exit_required'):
                print('END', k, json.dumps({x: r.get(x) for x in ('completion', 'failure', 'reason', 'error')}, ensure_ascii=False)[:400], flush=True)
                if k == 'director_training_finished':
                    return


if __name__ == '__main__':
    main()
