"""Measured overshoot and issued counter-rudder during uninterrupted absolute-heading orders."""
import argparse
import json
import math
from pathlib import Path

from analyze_secondary_convergence import read


def signed(degrees):
    return (degrees + 180) % 360 - 180


def audit(folder):
    orders = {e['observed_sequence']: e['proposal'] for e in read(folder/'director-training.jsonl')
              if e.get('kind') == 'director_strategy'}
    episodes, current, active = [], None, None
    for f in read(folder/'director-frames.jsonl'):
        seq, clock = f['sequence'], f['game_clock']
        current = orders.get(seq, current)
        combo = current['tactical'] if current and clock <= current['expiresAt'] else {}
        own = (f['components']['visible_entities'].get(str(f['own_ship']['uiId'])) or {}).get('mapPosition') or {}
        if combo.get('mode') != 'heading' or combo.get('releaseRudder') is not None or own.get('yaw') is None:
            active = None
            continue
        goal = combo['heading']
        error = signed(goal - math.degrees(own['yaw']))
        key = [combo.get('target'), combo.get('side'), combo.get('gear')]
        if (active is None or seq != active['last_seq']+1 or clock-active['last_s'] > 1
                or active['controls'] != key or abs(signed(goal-active['heading'])) > .2):
            active = dict(controls=key, heading=goal, start_s=clock, initial_error=error,
                          arrived_s=None, overshoot_deg=0., first_counter_order_s=None)
            episodes.append(active)
        active.update(last_seq=seq, last_s=clock)
        # Require an approach from outside the band to distinguish a fresh turn from holding course.
        if abs(active['initial_error']) <= 2:
            continue
        direction = math.copysign(1, active['initial_error'])
        if active['arrived_s'] is None and abs(error) <= 2:
            active['arrived_s'] = clock
        if active['arrived_s'] is not None:
            active['overshoot_deg'] = max(active['overshoot_deg'], -direction*error)
            rudder = (current['execution'].get('steeringProposal') or {}).get('rudder')
            if rudder is not None and direction*rudder < 0 and active['first_counter_order_s'] is None:
                active['first_counter_order_s'] = clock
    observed = [e for e in episodes if e['arrived_s'] is not None and e['last_s']-e['arrived_s'] >= 3]
    return dict(capture=folder.name, arrived_with_three_seconds_followup=len(observed),
                counter_order_after_arrival=sum(e['first_counter_order_s'] is not None for e in observed),
                overshoot_above_two_degrees=sum(e['overshoot_deg'] > 2 for e in observed),
                observed_episodes=observed, all_episodes=len(episodes))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    result = audit(args.folder)
    args.output.write_text(json.dumps(result, indent=2), encoding='utf8')
    print({k:v for k,v in result.items() if k != 'observed_episodes'})
