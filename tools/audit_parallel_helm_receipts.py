"""Offline discrete helm receipts. Observed ACK times are sampling upper bounds."""
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median
import argparse
import json


def audit(frames, events):
    samples = {}
    context = None
    for f in frames:
        identity = (f['session'], f['battle_serial'], f['own_ship']['uiId'])
        if context is None:
            context = identity
        if context != identity or f['sequence'] in samples:
            raise ValueError('mixed or duplicate frame identities')
        axes = {r['data']['type']: r['data']['state']
                for r in f['components']['global'].get('cruise', [])}
        samples[f['sequence']] = (f['game_clock'], axes)
    receipts = defaultdict(list)
    for event in events:
        r = event.get('receipt') or {}
        if event['kind'] == 'scoped_input' and r.get('kind') == 'navigation_key' and r.get('input_inserted'):
            receipts[r['observed_sequence']].append(r)
    if receipts.keys() - samples.keys():
        raise ValueError('missing input source frames')
    rows, pending, pairs = [], {}, []
    for seq, (clock, axes) in sorted(samples.items()):
        for axis, row in list(pending.items()):
            if axis not in axes or clock < row['sent']:
                continue
            if axes[axis] != row['before']:
                row.update(status='matched' if axes[axis] == row['expected'] else 'unexpected',
                           observed=axes[axis], ack_frame=seq,
                           upper_ms=round(1000*(clock-row['sent']), 2))
                del pending[axis]
        times = {}
        for r in receipts[seq]:
            key = r['key']
            axis = {'w':0,'s':0,'q':1,'e':1}[key]
            if axis in pending:
                pending[axis]['status'] = 'superseded'
            times[axis] = r['now_game']
            row = dict(frame=seq, key=key, axis=('telegraph','rudder')[axis],
                       before=axes[axis], expected=axes[axis]+(1 if key in 'we' else -1),
                       sent=times[axis], status='no_observation')
            rows.append(row)
            pending[axis] = row
        if len(times) == 2:
            pairs.append(dict(frame=seq, spread_ms=round(abs(times[1]-times[0])*1000, 3)))
    summary = {}
    for axis in ('telegraph', 'rudder'):
        group = [r for r in rows if r['axis']==axis]
        matched = [r for r in group if r['status']=='matched']
        summary[axis] = dict(status=Counter(r['status'] for r in group),
                             next_sequence=sum(r['ack_frame']==r['frame']+1 for r in matched),
                             median_upper_ms=median(r['upper_ms'] for r in matched) if matched else None)
    return dict(summary=summary, paired_inputs=pairs, inputs=rows)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('folder', type=Path)
    cli.add_argument('--output', type=Path)
    cli.add_argument('--frames', nargs=2, type=int, metavar=('START','END'))
    args = cli.parse_args()
    with (args.folder/'director-frames.jsonl').open('rb') as f, (args.folder/'director-training.jsonl').open('rb') as e:
        report = audit(map(json.loads, f), map(json.loads, e))
    if args.output:
        args.output.write_text(json.dumps(report, indent=2), encoding='utf8')
    print(json.dumps(report['summary']))
    print(report['paired_inputs'][:6])
    if args.frames:
        print([r for r in report['inputs'] if args.frames[0] <= r['frame'] <= args.frames[1]])
