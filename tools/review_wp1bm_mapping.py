"""Compare received damage rows with shell callbacks on the capture clock."""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

from review_wp1b_measurements import analyze
from summarize_feedback_capture import feedback_rows


def review(folder):
    summary = analyze(folder)
    events = {}
    ships = {}
    frames = []
    max_hp = {}
    for frame in feedback_rows(folder):
        visible = frame.get('components', {}).get('visible_entities', {})
        if 'own_ship' in frame:
            frames.append(frame['probe_sampling']['capture_elapsed_wall_seconds'])
            own = frame['own_ship']
            own_id = visible.get(str(own['uiId']), {}).get('vehicle', {}).get('id')
            if own_id is not None:
                max_hp[own_id] = own['health']['maxHealth']
        for ship in frame.get('visible_ships', []):
            ui = str(ship['uiId'])
            identity = visible.get(ui, {}).get('vehicle', {}).get('id')
            if identity is not None:
                binding = dict(ui_id=ship['uiId'], subtype=ship['subtype'],
                               parameter_id=ship['parameter_binding'].get('parameter_id'))
                if identity in ships and binding != ships[identity]:
                    raise ValueError('vehicle binding changed within the battle')
                ships[identity] = binding
        for event in frame.get('battle_feedback', {}).get('events', []):
            key = event['session'], event['battle_serial'], event['sequence']
            events[key] = event
    damage = []
    shells = []
    values = defaultdict(Counter)
    for event in sorted(events.values(), key=lambda e: e['sequence']):
        args = event['payload']['args']
        t = event['capture_elapsed_wall_seconds']
        if event['event'] == 'onReceiveShellInfo':
            shells.append(dict(t=t, seq=event['sequence'], arg0=args[0],
                               arg1=args[1], ammo=args[2]))
        if event['event'] == 'onReceiveDamagesOnShip':
            for item in args[1]['items']:
                fields = item.get('fields', {})
                for name, value in fields.items():
                    values[name][json.dumps(value, sort_keys=True)] += 1
                damage.append(dict(t=t, seq=event['sequence'], victim=args[0], fields=fields))
    for hit in damage:
        near = sorted(shells, key=lambda sh: abs(sh['t'] - hit['t']))
        hit['nearest'] = near[0] if near else None
        hit['within_half_second'] = [sh['seq'] for sh in near if abs(sh['t'] - hit['t']) <= .5]
        same = [sh for sh in near if sh['arg0'] == hit['victim']
                and sh['arg1'] == hit['fields'].get('vehicleID')]
        hit['nearest_matching_ids'] = same[0] if same else None
    result = dict(summary=summary, vehicles=ships, value_counts=values, damage=damage, shells=shells)
    (folder / 'mapping-measurements.json').write_text(json.dumps(result, indent=2), encoding='utf8')
    frame_interval = median(b-a for a,b in zip(frames,frames[1:]))
    periodic = defaultdict(list)
    for i, hit in enumerate(damage):
        hp = max_hp.get(hit['victim'])
        amount = hit['fields'].get('damage')
        source = hit['fields'].get('vehicleID')
        if hp and amount is not None and source is not None and abs(amount/(.003*hp)-1) <= .005:
            periodic[hit['victim'],source].append(i)
    ticks = set()
    for indices in periodic.values():
        # Require neighbours in a run, allowing split or missed ticks.
        run = []
        for i in indices:
            if run:
                elapsed = damage[i]['t'] - damage[run[-1]]['t']
                half_ticks = round(elapsed/.55)
                if not (1 <= half_ticks <= 5 and abs(elapsed/(.55*half_ticks)-1) <= .10):
                    if len(run) >= 3:
                        ticks.update(run)
                    run = []
            run.append(i)
        if len(run) >= 3:
            ticks.update(run)
    # Use complete recurring ticks to estimate one half-period per battle.
    periods = []
    for indices in periodic.values():
        for a,b in zip(indices,indices[1:]):
            dt = damage[b]['t'] - damage[a]['t']
            if a in ticks and b in ticks and .99 <= dt <= 1.21:
                periods.append(dt)
    quantum = median(periods)/2 if len(periods) >= 3 else .6
    # Quantify callback jitter independently of candidate shell/damage pairs.
    upper_quantum = sorted(periods)[(95*len(periods)-1)//100]/2 if len(periods)>=3 else quantum
    classified = []
    for i, hit in enumerate(damage):
        near = hit['nearest_matching_ids']
        lag = abs(hit['t'] - near['t']) if near else None
        def label(window):
            if i in ticks:
                return 'periodic_likely_fire'
            return 'shell_time_match' if lag is not None and lag <= window else 'unclassified'
        classified.append(dict(row=i, seq=hit['seq'], label=label(upper_quantum),median_quantum_label=label(quantum),
                               full_frame_label=label(frame_interval),nearest_same_source_s=lag))
    report = dict(median_full_frame_interval_s=frame_interval, event_quantum_s=quantum,
                  matching_window_s=upper_quantum, period_samples=len(periods), quantum_source='periodic_half_period' if len(periods)>=3 else 'fallback',
                  counts=Counter(x['label'] for x in classified),
                  full_frame_counts=Counter(x['full_frame_label'] for x in classified),
                  max_hp=max_hp, rows=classified)
    (folder/'damage-classification.json').write_text(json.dumps(report,indent=2),encoding='utf8')


if __name__ == '__main__':
    review(Path(sys.argv[1]))
