"""Compare a one-match UI diagnostic with the matching compact replay, offline."""
import argparse
from collections import Counter
import json
from math import isfinite
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wows_autopilot.sandbox_replay_codec import iter_frames


def episodes(report):
    if (report.get('schema') != 1 or report.get('clock') != 'game_seconds'
            or report.get('state') != 'finished' or report.get('read_only') is not True):
        raise ValueError('completed diagnostic required')
    rows = report['rows']
    if len(rows) > 768:
        raise ValueError('sample budget exceeded')
    groups = []
    current = None
    last = -1.
    for row in rows:
        t = row['t']
        if not isfinite(t) or t < last or type(row.get('active')) is not bool:
            raise ValueError('bad observation sequence')
        last = t
        if not row['active']:
            current = None
        else:
            if current is None:
                current = []
                groups.append(current)
            current.append(row)
    return groups


def classify(group, target, end):
    # The recorded insertion clock follows button release. Never assign
    # inferred clock offsets to individual key transitions.
    offsets, selected, other, readable = [], [], [], 0
    for row in group:
        ui = row['ui']
        ids = ui.get('selectedMouseHandler')
        if isinstance(ids, list):
            readable += 1
            if target in ids:
                selected.append(row['t'])
            if any(i != target for i in ids):
                other.append(row['t'])
        for item in ui.get('nearest', []):
            if item.get('id') == target:
                offsets.append(dict(ms=round(1000*(row['t']-end), 1),
                                    dx=item['dx'], dy=item['dy'],
                                    centered=item.get('centered'), radius=item.get('radius')))
    return dict(samples=len(group), offsets=offsets, selected_samples=len(selected) if readable else None,
                other_samples=len(other) if readable else None,
                first_selected_ms=round(1000*(selected[0]-end), 1) if selected else None,
                gui_samples=sum(row['ui'].get('over_gui') is True for row in group))


def review(frames, report):
    groups = episodes(report)
    attempts = []
    pending = {}
    seen = set()
    for frame in frames:
        for event in frame.get('operations', []):
            kind = event.get('kind')
            if kind == 'secondary_lock' and event.get('input_inserted') is True:
                ident = event['secondary_target_id']
                end = event['now_game']
                seq = event['observed_sequence']
                if (ident, seq, end) in seen:
                    continue
                seen.add((ident, seq, end))
                item = dict(frame=seq, id=ident, end=end, os_cursor=event.get('cursor_at_point'),
                            age_ms=event.get('screen_age_ms'), acknowledged=None)
                pending[ident] = item
                attempts.append(item)
            elif kind == 'secondary_marker_receipt':
                item = pending.get(event.get('target_id'))
                if item and item['frame'] < event['source_frame'] <= item['frame']+8:
                    item['acknowledged'] = event.get('confirmed')
                    pending.pop(item['id'])
    # Match only one-to-one overlaps. An absent or ambiguous observation
    # supplies no information about the UI's hover state.
    matches = [[i for i, g in enumerate(groups) if row['end']-.30 <= g[-1]['t']
                and g[0]['t'] <= row['end']+.10] for row in attempts]
    uses = Counter(i for candidates in matches for i in candidates)
    for row, candidates in zip(attempts, matches):
        if len(candidates) == 1 and uses[candidates[0]] == 1:
            row.update(match='unique', **classify(groups[candidates[0]], row['id'], row['end']))
        else:
            row['match'] = 'ambiguous' if candidates else 'missing'
    return dict(episodes=len(groups), counters=report.get('counters'), attempts=attempts)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('replay', type=Path)
    p.add_argument('summary', type=Path)
    p.add_argument('output', type=Path)
    args = p.parse_args()
    result = review(iter_frames(args.replay, with_tracks=False), json.loads(args.summary.read_bytes()))
    args.output.write_text(json.dumps(result, indent=2), encoding='utf8')
    print('episodes', result['episodes'], 'diagnostic', result['counters'])
    print('attempts', len(result['attempts']), 'joined', sum(a['match']=='unique' for a in result['attempts']))
