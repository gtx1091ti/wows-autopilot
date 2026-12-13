"""Offline scenario matrix. Synthetic coverage is NOT live performance evidence."""
import json
import time
from dataclasses import asdict, replace
from pathlib import Path

from .model import Contact, MapGeometry, Observation, OwnShip, Profile, Torpedo
from .navigation import evaluate
from .policy import Controller


def scenario_matrix():
    maps = [
        MapGeometry('synthetic-open', (-20, -20, 20, 20), verified=True),
        MapGeometry('synthetic-forward-island', (-20, -20, 20, 20),
                    (((-.7, 1.5), (.7, 1.5), (.7, 3), (-.7, 3)),), True),
        MapGeometry('synthetic-channel', (-20, -20, 20, 20),
                    (((-3, -1), (-1, -1), (-1, 7), (-3, 7)), ((1, -1), (3, -1), (3, 7), (1, 7))), True),
        MapGeometry('synthetic-map-edge', (-2, -2, 2, 2), verified=True),
    ]
    threats = {
        'bow_bb': (Contact('bb', 'BB', 0, 8, 100, line_of_sight=True, secondary_arc=True),),
        'flank_bb': (Contact('bb', 'BB', 8, 0, 100, line_of_sight=True, secondary_arc=True),),
        'crossfire': (Contact('bb1', 'BB', 8, 0, 100), Contact('bb2', 'BB', 0, 8, 100)),
        'close_dd': (Contact('dd', 'DD', 1, 4, 100, torpedo_capable=True, line_of_sight=True,
                             secondary_arc=True, marker=(400, 300)), Contact('bb', 'BB', 0, 9, 100)),
    }
    for geometry in maps:
        for name, contacts in threats.items():
            for heading in (0, 90, 180, 270):
                yield f'{geometry.name}/{name}/{heading}', Observation(
                    frame_id=f'{geometry.name}-{name}-{heading}', observed_at=100, phase='battle', confidence=1,
                    own=OwnShip(0, 0, heading, .08, 70000, 80000), map=geometry,
                    contacts=contacts, battle_id='synthetic', ship='Schlieffen', mode='asymmetric')


def run_matrix(output: Path):
    rows = []
    profile = Profile()
    start = time.perf_counter()
    for name, obs in scenario_matrix():
        t0 = time.perf_counter()
        decision = Controller(profile).decide(obs, 100)
        chosen = decision.metrics.get('navigation')
        baseline = evaluate(obs, obs.contacts, [], obs.contacts[0], obs.own.heading, 1, profile)
        rows.append({'scenario': name, 'source': 'synthetic', 'decision': asdict(decision),
                     'baseline_straight_ahead': baseline,
                     'policy_ms': (time.perf_counter() - t0) * 1000,
                     'residual_risk': bool(chosen and (chosen['collision_risk'] or chosen['torpedo_risk'] or chosen['broadside_exposure']))})
    report = {'evidence_kind': 'synthetic_kinematic_scenarios', 'live_game_verified': False,
              'calibration_verified': False, 'real_maps_tested': [], 'live_battles_completed': 0,
              'scenario_count': len(rows), 'elapsed_seconds': time.perf_counter() - start,
              'residual_risk_scenarios': sum(v['residual_risk'] for v in rows),
              'profile': asdict(profile), 'scenarios': rows}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return {k: v for k, v in report.items() if k not in ('scenarios', 'profile')}
