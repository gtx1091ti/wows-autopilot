"""Follow short-horizon terrain-turn proposals through subsequent decisions and hull observations."""
import argparse
from bisect import bisect_left
import json
import math
from pathlib import Path

from analyze_secondary_convergence import read


def angle_error(a,b):
    return abs((a-b+180)%360-180)


def audit(folder):
    orders=[e['proposal'] for e in read(folder/'director-training.jsonl') if e.get('kind')=='director_strategy']
    poses=[]
    for f in read(folder/'director-frames.jsonl'):
        own=f['own_ship']
        mp=(f['components']['visible_entities'].get(str(own['uiId'])) or {}).get('mapPosition') or {}
        if own.get('alive') and mp.get('yaw') is not None:
            poses.append((f['game_clock'],math.degrees(mp['yaw'])%360))
    clocks=[p[0] for p in poses]
    cases=[]
    for i,p in enumerate(orders):
        s=p['strategy'];turn=s.get('terrainBreak') or {}
        if ((s.get('engagementBasis') or {}).get('previousTacticalForecastInvalidated') or turn.get('due')
                or not 0<(turn.get('plannedAt') or 0)<=15):continue
        at=p['issuedAt'];deadline=at+turn['plannedAt'];expiry=p['expiresAt']
        status='incomplete';update=None
        for q in orders[i+1:]:
            now=q['issuedAt'];n=q['strategy'];b=n.get('terrainBreak') or {}
            update=q
            if now>expiry:status='lease_lapsed';break
            valid=not (n.get('engagementBasis') or {}).get('previousTacticalForecastInvalidated')
            same=(q['tactical'].get('target')==p['tactical'].get('target') and q['tactical'].get('side')==p['tactical'].get('side'))
            if (valid and same and b.get('due') and q['tactical'].get('mode')=='heading' and
                    angle_error(q['tactical']['heading'],turn['heading'])<=2):
                status='issued_matching_heading';break
            if not valid or not same or not b or angle_error(b['heading'],turn['heading'])>2:
                status='superseded';break
            if abs(now+b['plannedAt']-deadline)>1:
                status='retimed';break
            expiry=q['expiresAt']
            if now>deadline+1:status='past_due';break
        k=bisect_left(clocks,deadline);j=bisect_left(clocks,at)
        cases.append(dict(capture=folder.name,sequence=p['sourceSequence'],issued_at=at,lead_s=turn['plannedAt'],
            proposed_heading=turn['heading'],status=status,update_seq=update['sourceSequence'] if update else None,
            update_after_s=update['issuedAt']-at if update else None,update_reason=update['diagnostics'].get('decisionReason') if update else None,
            update_combo=update['tactical'] if update else None,
            heading_at_start=poses[j][1] if j<len(poses) and clocks[j]-at<.6 else None,
            heading_near_original_deadline=poses[k][1] if k<len(poses) and clocks[k]-deadline<.6 else None))
    return cases


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('folders',nargs='+',type=Path);p.add_argument('--output',required=True,type=Path)
    args=p.parse_args()
    cases=[case for folder in args.folders for case in audit(folder)]
    report=dict(cases=cases,scope='Issued matching heading is a planning event, not a verified physical turn. A revised time (>1 s) or heading (>2 deg) is a new plan for comparison.')
    args.output.write_text(json.dumps(report,indent=2),encoding='utf8')
    for c in cases:print(c['capture'],c['sequence'],c['status'],c['update_after_s'],c['heading_at_start'],c['heading_near_original_deadline'])
