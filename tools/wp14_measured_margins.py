"""WP14: derive every navigation margin from measurement instead of hand-set constants.

Route clearance (centre of the ideal route to the exact shoreline) =
    half beam of the hull capsule
  + capsule half-axis x sin(heading tracking error p95)   (hull swings off the route direction)
  + cross-track error p95                                   (centre drifts off the predicted track)
over the planner horizon (15 s window of the live forecast audit, all states). The field's own
sampling uncertainty (half a cell diagonal) is already subtracted inside FieldRouter.clearance.
The ideal route is only an estimate: executable commands are separately checked by envelope
rollouts against the exact hull capsule (gap < 0 = contact).
"""
import json, math, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HALF_BEAM_KM, CAPSULE_TIP_KM = .0336, .28205   # terrain_field.js / land_distance.tips (Schlieffen hull)


def main():
    audit = json.loads((ROOT / 'output/wp-reports/WP14-forecast-audit.json').read_text(encoding='utf8'))
    g = audit['groups']['15|all']
    axis = CAPSULE_TIP_KM - HALF_BEAM_KM
    heading = axis * math.sin(math.radians(g['hdg']['p95']))
    cross = g['cross']['p95'] / 1000
    route = HALF_BEAM_KM + heading + cross
    # Manoeuvring room (soft, performance): lateral room for a 45 deg course change at full speed on
    # full rudder, R(1-cos45), R = half the model's tactical diameter (WP14-intent-execution.json),
    # plus the tracking uncertainty. Used to score/route, never as a hard veto.
    env = json.loads((ROOT / 'output/wp-reports/WP14-intent-execution.json').read_text(encoding='utf8'))['envelope']
    full = next(r for r in env['turning'] if r['gear'] == 4 and r['rudder'] == 2)
    radius = full['tactical_diameter_m'] / 2000
    manoeuvre = radius * (1 - math.cos(math.radians(45))) + heading + cross
    out = {'source': 'output/wp-reports/WP14-forecast-audit.json', 'model_identity': audit['model_identity'],
           'window_s': 15, 'samples': g['n'],
           'route_clearance_km': round(route, 4),
           # Beyond the exact hull capsule, an envelope rollout's own 15 s tracking uncertainty.
           'envelope_tracking_km': round(heading + cross, 4),
           'manoeuvre_clearance_km': round(manoeuvre, 4), 'full_speed_turn_radius_km': radius,
           'near_shore_speed_ratio': .5,
           'terms_km': {'half_beam': HALF_BEAM_KM, 'heading_swing': round(heading, 4), 'cross_track_p95': round(cross, 4)},
           'heading_p95_deg': g['hdg']['p95'], 'replaces': {'FieldRouter.margin': .65, 'circle_proxy_route_margin': 1.2,
                        'field_rollout_soft_buffer': .3, 'field_score_clearance_term': .6, 'field_hold_original_min_clear': .45,
                        'platform_and_python_field_guard': .3, 'ship_centre_distance': .45}}
    (ROOT / 'output/wp-reports/WP14-measured-margins.json').write_text(json.dumps(out, indent=1), encoding='utf8')
    print(json.dumps(out))


if __name__ == '__main__':
    main()
