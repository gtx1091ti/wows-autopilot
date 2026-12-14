"""Read one compact replay's port and marker evidence, optionally joining a UI sample."""
import argparse
from collections import Counter
import json
from math import isfinite
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wows_autopilot.sandbox_replay_codec import iter_frames

# Nominal Ctrl tail after LMB up in BoundedInput.click. The replay records
# completion, not individual transitions. This is a comparison window only.
CTRL_TAIL_MS = 25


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
    aligned = []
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
                # The UI can briefly retain the former handler before it
                # processes the new cursor position. Report that separately.
                if (ids == [target] and ui.get('over_gui') is False and ui.get('geometry') == 'observed'
                        and abs(item['dx']) <= 6 and abs(item['dy']+25) <= 6):
                    aligned.append(row['t'])
                offsets.append(dict(ms=round(1000*(row['t']-end), 1),
                                    dx=item['dx'], dy=item['dy'],
                                    centered=item.get('centered'), radius=item.get('radius')))
    if selected:
        timing = ('before_tail' if selected[0] <= end-CTRL_TAIL_MS/1000
                  else 'in_tail' if selected[0] <= end else 'after_end')
    else:
        timing = 'not_observed' if readable == len(group) else 'unknown'
    return dict(samples=len(group), offsets=offsets, selected_samples=len(selected) if readable else None,
                first_hover=timing, readable_samples=readable,
                other_samples=len(other) if readable else None,
                first_selected_ms=round(1000*(selected[0]-end), 1) if selected else None,
                first_aligned_hover_ms=round(1000*(aligned[0]-end), 1) if aligned else None,
                gui_samples=sum(row['ui'].get('over_gui') is True for row in group))


def review(frames, report=None):
    groups = episodes(report) if report is not None else []
    attempts = []
    receipts = {}
    displays = {}
    reservations = set()
    seen = set()
    for frame in frames:
        for event in frame.get('operations', []):
            kind = event.get('kind')
            seq = event.get('source_frame')
            if kind == 'port_queue_reservation':
                detector, loaded = event.get('detector'), event.get('ocr_loaded')
                if detector in ('solo_header', 'ocr') and type(loaded) is bool:
                    reservations.add((detector, loaded))
                else:
                    reservations.add(None)
            elif kind in ('viewport_mapping_verified', 'viewport_suspended',
                        'projection_viewport_mismatch', 'viewport_rebound'):
                if type(seq) is int:
                    keys = ('width', 'height') if kind == 'viewport_rebound' else ('client_width_px', 'client_height_px')
                    size = tuple(event.get(k) for k in keys)
                    valid = (kind in ('viewport_mapping_verified', 'viewport_rebound')
                             and all(type(v) is int and v > 0 for v in size))
                    displays[seq] = size if valid else None
            elif kind == 'secondary_lock' and event.get('input_inserted') is True:
                ident = event['secondary_target_id']
                end = event['now_game']
                seq = event['observed_sequence']
                if (ident, seq, end) in seen:
                    continue
                seen.add((ident, seq, end))
                item = dict(frame=seq, id=ident, end=end, os_cursor=event.get('cursor_at_point'),
                            age_ms=event.get('screen_age_ms'), acknowledged=None)
                for key in ('hover_state', 'hover_reads', 'requested_hold_ms', 'hold_ms',
                            'hover_reread', 'hover_unavailable_reason'):
                    if key in event:
                        item[key] = event[key]
                attempts.append(item)
            elif kind == 'secondary_marker_receipt':
                if type(event.get('confirmed')) is bool and type(seq) is int and type(event.get('target_id')) is int:
                    key = (seq, event['target_id'])
                    receipts.setdefault(key, set()).add(event['confirmed'])
    # Compact frames can carry an older receipt after a same-frame retry.
    # Join by source sequence, with receipts preceding any new input on it.
    attempts.sort(key=lambda a: (a['frame'], a['end']))
    pending = {}
    queue = iter(attempts)
    current = next(queue, None)
    for (seq, ident), values in sorted(receipts.items()):
        while current and current['frame'] < seq:
            pending[current['id']] = current
            current = next(queue, None)
        item = pending.pop(ident, None)
        if item and seq <= item['frame']+8 and len(values) == 1:
            item.update(acknowledged=next(iter(values)), receipt_frame=seq)
    by_client = {}
    for row in attempts:
        last = max((seq for seq in displays if seq <= row['frame']), default=None)
        size = displays.get(last)
        client = '%dx%d' % size if size else 'unknown'
        row['client'] = client
        counts = by_client.setdefault(client, dict(attempts=0, cursor_verified=0, cursor_unknown=0,
                                                   confirmed=0, unconfirmed=0, missing=0))
        counts['attempts'] += 1
        counts['cursor_verified'] += int(row['os_cursor'] is True)
        counts['cursor_unknown'] += int(type(row['os_cursor']) is not bool)
        counts[{True:'confirmed', False:'unconfirmed', None:'missing'}[row['acknowledged']]] += 1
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
    # Old replays, takeovers and conflicting receipts cannot attest to an OCR-free queue.
    reservation = None
    if len(reservations) == 1 and None not in reservations:
        detector, loaded = next(iter(reservations))
        reservation = dict(detector=detector, ocr_loaded=loaded)
    return dict(port_queue_reservation=reservation,
                episodes=len(groups), counters=report.get('counters') if report else None,
                by_client=by_client, nominal_tail_ms=CTRL_TAIL_MS, attempts=attempts)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('replay', type=Path)
    p.add_argument('summary', type=Path, nargs='?', help='optional matching MarkerReview summary')
    p.add_argument('output', type=Path)
    args = p.parse_args()
    result = review(iter_frames(args.replay, with_tracks=False),
                    json.loads(args.summary.read_bytes()) if args.summary else None)
    args.output.write_text(json.dumps(result, indent=2), encoding='utf8')
    print('episodes', result['episodes'], 'diagnostic', result['counters'])
    print('attempts', len(result['attempts']), 'joined', sum(a['match']=='unique' for a in result['attempts']))
