"""Measure actual observed VM time intervals. The requested limit is never a measured FPS."""
import argparse,json,math,statistics,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.sandbox_replay_codec import iter_frames,SUFFIXES


def read(path):
    if path.name.endswith(SUFFIXES):
        yield from iter_frames(path,with_tracks=False)
    else:
        with path.open('rb') as f:
            for l in f:
                if l.endswith(b'\n'):yield json.loads(l)


def measure(frames):
    seen=set();samples=[];callbacks=lost=errors=0;clocks=[]
    identity=None
    for frame in frames:
        batch=frame.get('own_motion_samples')
        if not batch:continue
        seq=frame.get('source_frame',frame.get('sequence'))
        capture=frame.get('capture_id') or (frame['probe_sampling']['capture_limits']['id'])
        if identity is None:identity=capture
        if capture!=identity:raise ValueError('mixed captures')
        if seq in seen:continue
        if batch['target_hz']!=60 or batch['clock']!='game_seconds' or len(batch['rows'])>40:
            raise ValueError('unsupported batch')
        seen.add(seq);clocks.append(frame['game_clock'])
        callbacks+=batch['ticks'];lost+=batch['missed'];errors+=batch['errors']
        samples.extend(batch['rows'])
    if len(samples)<2:return dict(capture=identity,available=False,batches=len(seen))
    gaps=[b[0]-a[0] for a,b in zip(samples,samples[1:])]
    if any(not math.isfinite(g) or g<=0 for g in gaps):raise ValueError('duplicate or regressing positions clock')
    unchanged=sum(a[1:]==b[1:] for a,b in zip(samples,samples[1:]))
    elapsed=samples[-1][0]-samples[0][0]
    return dict(capture=identity,available=True,batches=len(seen),positions=len(samples),
        full_observation_hz=(len(clocks)-1)/(clocks[-1]-clocks[0]) if clocks[-1]>clocks[0] else None,
        callback_hz=callbacks/(clocks[-1]-clocks[0]) if clocks[-1]>clocks[0] else None,
        observed_hz=len(gaps)/elapsed,median_ms=statistics.median(gaps)*1000,
        p95_ms=sorted(gaps)[math.ceil(.95*len(gaps))-1]*1000,max_ms=max(gaps)*1000,
        unchanged_positions=unchanged,missed_sample_slots=lost,read_errors=errors,gaps_over_33ms=sum(g>1/30 for g in gaps),
        scope='Real callback positions in game time. Does not measure display FPS. Missing batches affect coverage.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path',type=Path)
    args=parser.parse_args()
    print(json.dumps(measure(read(args.path)),indent=2))

