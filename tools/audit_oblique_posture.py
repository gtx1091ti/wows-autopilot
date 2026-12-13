"""Compare requested bow/stern angles with actual same-target bearings in battle frames."""
import argparse
import json
import math
from collections import Counter
from pathlib import Path

from analyze_secondary_convergence import read


def audit(folder):
    arena = json.loads((folder / 'director-public-map.json').read_bytes())
    orders = {}
    for event in read(folder / 'director-training.jsonl'):
        if event.get('kind') == 'director_strategy':
            orders[event['observed_sequence']] = event['proposal']
    counts = Counter()
    bands = Counter()
    current = None
    episodes = []
    last_sequence = None
    previous_inside = False
    run_start = None
    for frame in read(folder / 'director-frames.jsonl'):
        current = orders.get(frame['sequence'], current)
        if not current or frame['game_clock'] > current['expiresAt']:
            continue
        command = current['tactical']
        angle = command.get('angle')
        target = command.get('target')
        if angle is None or target is None:
            continue
        counts[angle] += 1
        if not (30 <= angle <= 40 or 140 <= angle <= 150):
            continue
        entities = frame['components']['visible_entities']
        own = entities.get(str(frame['own_ship']['uiId']), {}).get('mapPosition') or {}
        enemy = entities.get(str(target), {}).get('mapPosition') or {}
        origin, point = own.get('position'), enemy.get('position')
        if not origin or not point or own.get('yaw') is None:
            continue
        east = (point['x'] - origin['x']) * arena['widthKm']
        north = (origin['y'] - point['y']) * arena['heightKm']
        bearing = math.degrees(math.atan2(east, north) - own['yaw'])
        signed_relative = (bearing + 180) % 360 - 180
        relative = abs(signed_relative)
        axis = relative if angle <= 40 else 180 - relative
        bands[(angle, 'observed')] += 1
        if 30 <= axis <= 40:
            bands[(angle, 'in_band')] += 1
        side = command.get('side')
        if side not in (-1, 1):
            continue
        inside = 30 <= axis <= 40 and signed_relative * side > 0
        clock = frame['game_clock']
        key = [target, side, angle]
        if (not episodes or episodes[-1]['order'] != key or
                last_sequence != frame['sequence'] - 1 or clock - episodes[-1]['last_s'] > 1):
            forecast = current['strategy'].get('secondaryOpportunity') or {}
            feedback = current['execution'].get('intentFeedback') or {}
            if ((current['strategy'].get('engagementBasis') or {}).get('previousTacticalForecastInvalidated')
                    or feedback.get('requested') != feedback.get('executed')):
                forecast = {}
            predicted = forecast.get('firstRequestedPostureSeconds')
            episodes.append(dict(order=key, first_s=clock, last_s=clock, first_in_band_after_s=None,
                                 predicted_at=current['issuedAt'] + predicted if predicted is not None else None,
                                 predicted_at_order_start=frame['sequence'] == current.get('sourceSequence'),
                                 first_within_two_degrees_at=None, longest_observed_hold_s=0, exits=0, wrong_side_frames=0))
            previous_inside = False
            run_start = None
        episode = episodes[-1]
        episode['last_s'] = clock
        if abs((signed_relative - side * angle + 180) % 360 - 180) <= 2 and episode['first_within_two_degrees_at'] is None:
            episode['first_within_two_degrees_at'] = clock
        if inside:
            if episode['first_in_band_after_s'] is None:
                episode['first_in_band_after_s'] = clock - episode['first_s']
            if not previous_inside:
                run_start = clock
            episode['longest_observed_hold_s'] = max(episode['longest_observed_hold_s'], clock - run_start)
        elif previous_inside:
            episode['exits'] += 1
        episode['wrong_side_frames'] += signed_relative * side < 0
        previous_inside = inside
        last_sequence = frame['sequence']
    return dict(capture=folder.name, requested_angles=dict(counts),
                observed_by_angle={a: dict(observed=bands[a, 'observed'], in_band=bands[a, 'in_band'])
                                   for a in sorted({32, 148} | {key[0] for key in bands})},
                episodes=episodes,
                scope='Episodes require consecutive observed frames, at most one second apart, with the same target, side and exact requested angle. Hold duration uses first and last in-band observations on the ordered side.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    report = audit(args.folder)
    args.output.write_text(json.dumps(report, indent=2), encoding='utf8')
    print(report['requested_angles'], report['observed_by_angle'])
