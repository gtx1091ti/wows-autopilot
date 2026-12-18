"""Offline displacement and bow errors using only the model bound at each anchor."""
from bisect import bisect_left
from collections import Counter, defaultdict
from math import hypot, isfinite
from pathlib import Path
import argparse
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.evaluate_fleet_trials import run
from wows_autopilot.control_rollout import Controls, MotionState
from wows_autopilot.fleet_motion import replay_motion_model
from wows_autopilot.navigation_receipts import after_key
from wows_autopilot.sandbox_replay_codec import iter_frames


def collect(frames):
    """A sandbox update may append input receipts to an already seen frame."""
    capture = installation = None
    samples, models, keys = {}, {}, set()
    excluded = {}
    for row in frames:
        if not row.get('capture_id'):
            raise ValueError('missing capture identity')
        if capture is None:
            capture = row['capture_id']
        if row['capture_id'] != capture:
            raise ValueError('mixed captures')
        seq = row.get('source_frame')
        if type(seq) is not int:
            continue
        if row.get('input_handoff') or (row.get('operator_control') or {}).get('manual'):
            excluded[seq] = 'manual_or_observer'
        for event in row.get('operations') or ():
            if event.get('kind') == 'navigation_key' and event.get('input_inserted') is True:
                t, key = event['now_game'], event['key']
                if not isfinite(t) or key not in ('w','s','q','e'):
                    raise ValueError('invalid steering receipt')
                keys.add((t, key))
        seed = row.get('motion_seed') or {}
        recipe = seed.get('motion_recipe')
        if not recipe:
            continue
        if seq != seed['sequence'] or row['game_clock'] != seed['clock']:
            raise ValueError('seed does not belong to this observation')
        if seed.get('profile_sha256') != recipe.get('candidate_sha256'):
            raise ValueError('motion identity changed')
        key = json.dumps(recipe, sort_keys=True, allow_nan=False)
        if key not in models:
            models[key] = replay_motion_model(recipe)
        profile = (recipe['build'], recipe['ship_parameter_id'], recipe['hull'], recipe['engine'],
                   tuple(recipe['equipment']), recipe['source_sha256'])
        if installation is not None and installation != profile:
            raise ValueError('hull or installed equipment changed within capture')
        installation = profile
        own = [s for s in (row.get('sandbox') or {}).get('ships',()) if s.get('team') == 'own']
        if own and (len(own)!=1 or own[0].get('parameter_id') != profile[1]):
            raise ValueError('different own ship in replay')
        ref = row.get('motion_observation') or {}
        position, unit = ref.get('native_xz'), ref.get('native_unit_km')
        if not position or not unit or unit <= 0:
            continue
        initial = MotionState(**seed['initial'])
        if initial.obstructed or seed.get('jammed_axes') or seed.get('rejected_channels'):
            excluded[seq] = 'impaired'
        heading = (row.get('observed') or {}).get('heading_deg')
        if heading is None:
            continue
        if len(position) != 2 or not all(isfinite(v) for v in (*position, unit, heading, seed['clock'])):
            raise ValueError('invalid motion observation')
        samples[seq] = (seed['clock'], initial, Controls(**seed['controls']), models[key],
                        position[0]*unit, position[1]*unit, heading)
    return capture, samples, sorted(keys), excluded


def evaluate(frames, *, delay=.15, stride=4, horizons=(5,15,30)):
    """Only future *commands* are replayed. Later pose/effects are evaluation labels."""
    if not 0 <= delay <= 1 or type(stride) is not int or stride < 1:
        raise ValueError('invalid command timing or sample stride')
    capture, samples, keys, excluded = collect(frames)
    seqs = sorted(samples)
    clocks = [samples[i][0] for i in seqs]
    if any(x>=y for x,y in zip(clocks,clocks[1:])):
        raise ValueError('replay clock moved backwards')
    groups = defaultdict(list)
    skipped = Counter()
    for i in range(0,len(seqs),stride):
        start, state, initial, model, x, n, _ = samples[seqs[i]]
        for h in horizons:
            j = bisect_left(clocks,start+h,i)
            if j>=len(seqs):
                continue
            segment = seqs[i:j+1]
            if seqs[j]-seqs[i] != j-i or any(b-a>.8 for a,b in zip(clocks[i:j],clocks[i+1:j+1])):
                skipped['observation_gap'] += 1
                continue
            blocked = next((excluded[k] for k in segment if k in excluded),None)
            if blocked:
                skipped[blocked] += 1
                continue
            end, _, _, _, east, north, heading = samples[seqs[j]]
            controls, last, steps = initial, start, []
            for stamp, key in keys[bisect_left(keys,(start,)):bisect_left(keys,(end-delay,))]:
                if stamp+delay>last:
                    steps.append((last,stamp+delay,controls))
                last = stamp+delay
                controls = after_key(controls,key)
            steps.append((last,end,controls))
            p = run(model,state,steps)
            error = (1000*hypot((p.x-state.x)-(east-x),(p.north-state.north)-(north-n)),
                     abs((p.heading_deg-heading+180)%360-180))
            changed = any(samples[k][3] is not model for k in segment)
            for label in ('all','effect_changed' if changed else 'steady_effects',
                          'reordered' if len(steps)>1 else 'held'):
                groups[f'{h}s_{label}'].append(error)
    def stats(rows):
        import numpy as np
        return dict(n=len(rows), **dict(zip(('position_m','heading_deg'),
            np.percentile(rows,[50,90],axis=0).T.round(4).tolist())))
    return dict(capture=capture, status='scored' if groups else 'insufficient_verified_motion_seeds',
                seeds=len(samples), command_delay_s=delay, unique_helm_inputs=len(keys),
                percentiles=[50,90], excluded=dict(skipped), windows={k:stats(v) for k,v in groups.items()})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archives', nargs='+', type=Path)
    parser.add_argument('--delay',type=float,default=.15)
    args = parser.parse_args()
    for archive in args.archives:
        print(json.dumps(evaluate(iter_frames(archive,with_tracks=False,strict=True),
                                  delay=args.delay), ensure_ascii=False, allow_nan=False))
