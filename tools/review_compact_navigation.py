"""Aggregate compact game replays without an active client or per-battle raw logs."""
from collections import Counter, defaultdict
from pathlib import Path
import argparse
import gzip
import json
import math
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.sandbox_replay_codec import iter_frames


def quantiles(values):
    values=sorted(v for v in values if math.isfinite(v))
    if not values:return None
    def at(f):
        p=f*(len(values)-1)
        lo,hi=math.floor(p),math.ceil(p)
        return round(values[lo]+(values[hi]-values[lo])*(p-lo),3)
    return dict(n=len(values),median=at(.5),p95=at(.95),maximum=at(1))


def review(frames):
    unique,observations,decisions={},{},{}
    handoff=False
    minimum=None
    capture=None
    last=None
    for r in frames:
        if capture is None:capture=r['capture_id']
        if capture!=r['capture_id']:raise ValueError('capture changed in stream')
        last=r
        n=r['source_frame']
        nav=r.get('navigation_review') or {}
        handoff=handoff or bool(r.get('input_handoff'))
        if nav.get('proposal_seq') is not None:
            count=((r.get('engagement_line') or {}).get('account') or {}).get('currentlyVisible')
            # Count visibility at acceptance. Later display repeats can have a different roster.
            decisions.setdefault(nav['proposal_seq'],(count,nav))
        if nav.get('validation_seq')==n:
            # A later successful check in the same frame does not erase a hold.
            for reason in nav.get('reasons') or ():
                if nav.get('held'):unique[n,reason]=1
        land=r.get('land_distance') or {}
        if land.get('state')=='measured':
            for tip in ('bow_km','stern_km'):
                gap=land.get(tip)
                if isinstance(gap,(int,float)) and math.isfinite(gap):
                    if minimum is None or gap<minimum['km']:
                        minimum=dict(km=gap,tip=tip,frame=n)
        observations[n]=observations.get(n,False) or r.get('collision_warning_level')==4
    if last is None:raise ValueError('empty replay')
    state=Counter()
    delays=defaultdict(list)
    replans=[]
    accepted=[]
    for seq,(count,nav) in decisions.items():
        ms=nav.get('acceptance_ms')
        if type(ms) in (int,float):accepted.append(ms)
        if type(ms) in (int,float) and type(count) is int:
            delays['0-3' if count<4 else '4-6' if count<7 else '7+'].append(ms)
        if nav.get('path_state'):state[nav['path_state']]+=1
        if nav.get('evasion') in ('planned','replanned','deferred','finished'):
            replans.append(dict(seq=seq,phase=nav['evasion'],reason=nav['evasion_reason'],
                                checked=nav.get('checked'),rejected=nav.get('terrain_rejected')))
    return dict(capture=capture,map=last['sandbox']['map']['name'],state=last['state'],
                source_frames=len(observations),decisions=len(decisions),totals=last.get('decision_totals'),
                minimum_tip_gap=minimum,collision_level_4=sum(observations.values()),
                handoff=handoff,steps=replans,path_states=dict(state),
                held_frame_count=len({i for i,k in unique}),hold_reasons=dict(Counter(k for i,k in unique)),
                acceptance_ms_by_visible={k:quantiles(v) for k,v in delays.items()},
                all_accepted_ms=quantiles(accepted))


def closed_review(path):
    # The display codec also reads active gzip tails. Reject these when measuring.
    with gzip.open(path,'rb') as f:
        while f.read(1024*1024):pass
    return review(iter_frames(path,with_tracks=False))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('replays',type=Path,nargs='+')
    parser.add_argument('--out',type=Path)
    args=parser.parse_args()
    result=json.dumps([closed_review(path) for path in args.replays],ensure_ascii=False,indent=2)
    if args.out:args.out.write_text(result,encoding='utf8')
    else:print(result)
